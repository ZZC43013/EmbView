"""
配置类 API 路由（阶段 A/D）

- 统一 GET/POST /api/settings（llm / embedding / translation / rerank 四块）
- 兼容旧端点：/api/config、/api/llm_settings、/api/embedding_settings、
  /api/translation_settings、/api/providers
- POST /api/settings/test_llm：测试 LLM 连接（D1）
"""
import os
import time
from typing import Any, Dict, Literal, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .state import (
    settings,
    sys_log,
    _save_env_settings,
    _mask_key,
    _embedding_signature,
    orchestrator,
    agent_engines,
    agent_engine_lock,
)
from . import state
from .common import ok

router = APIRouter(prefix="/api", tags=["settings"])


# ───────────────────────── Pydantic 请求模型 ─────────────────────────

class LlmSettingsRequest(BaseModel):
    provider: str = ""
    api_key: str = ""
    model: str = ""
    base_url: str = ""
    temperature: Optional[float] = None


class EmbeddingSettingsRequest(BaseModel):
    """嵌入 API 设置请求"""
    mode: Literal["api"] = "api"
    provider: str = "openai"
    api_key: str = ""
    base_url: str = ""
    model: str = "text-embedding-3-small"
    reuse_llm_key: bool = True


class TranslationSettingsRequest(BaseModel):
    """翻译 API 设置请求"""
    mode: Literal["llm"] = "llm"
    target_lang: str = "zh"
    reuse_llm_key: bool = True


class RerankSettingsRequest(BaseModel):
    """Rerank 精排设置请求（阶段 C）"""
    mode: Literal["off", "api"] = "off"
    api_base: str = ""
    api_key: str = ""
    api_model: str = ""
    top_n: int = 5


class SettingsRequest(BaseModel):
    """统一设置请求：按块更新，未传的块保持不变"""
    llm: Optional[LlmSettingsRequest] = None
    embedding: Optional[EmbeddingSettingsRequest] = None
    translation: Optional[TranslationSettingsRequest] = None
    rerank: Optional[RerankSettingsRequest] = None


# ───────────────────────── 统一设置端点（D1） ─────────────────────────

def _llm_settings_dict() -> dict:
    key = settings.llm.api_key
    return {
        'provider': settings.llm.provider,
        'model': settings.llm.model,
        'base_url': settings.llm.base_url,
        'temperature': settings.llm.temperature,
        'api_key_set': bool(key),
        'api_key_masked': _mask_key(key),
        'available': settings.llm.available,
    }


def _embedding_settings_dict() -> dict:
    key = settings.embedding.api_key
    return {
        'mode': settings.embedding.mode,
        'provider': settings.embedding.provider,
        'model': settings.embedding.model,
        'base_url': settings.embedding.base_url,
        'api_key_set': bool(key),
        'api_key_masked': _mask_key(key),
        'reuse_llm_key': settings.embedding.reuse_llm_key,
        'available': settings.embedding.available,
        'is_local': settings.embedding.is_local,
        'signature': _embedding_signature(settings.embedding),
    }


def _translation_settings_dict() -> dict:
    return {
        'mode': settings.translation.mode,
        'target_lang': settings.translation.target_lang,
        'reuse_llm_key': settings.translation.reuse_llm_key,
        'available': settings.translation.available,
    }


def _rerank_settings_dict() -> dict:
    key = settings.rerank.api_key
    return {
        'mode': settings.rerank.mode,
        'api_base': settings.rerank.api_base,
        'api_model': settings.rerank.api_model,
        'top_n': settings.rerank.top_n,
        'api_key_set': bool(key),
        'api_key_masked': _mask_key(key),
        'available': settings.rerank.available,
    }


def _providers_dict() -> dict:
    try:
        from llm.providers import list_all_providers
        return list_all_providers()
    except Exception as e:
        sys_log.warning("加载提供商列表失败: %s", e, exc_info=True)
        return {'llm': [], 'embedding': [], 'translation': []}


def _invalidate_engine_caches():
    """失效所有持有旧模型配置的单例，强制下次重新初始化。"""
    orchestrator._llm_agent_team = None
    orchestrator._ds_agent_team = None
    orchestrator._llm = None
    orchestrator._regex_extractor = None
    with agent_engine_lock:
        agent_engines.clear()
        state.agent_engine = None


@router.get("/settings")
def get_settings():
    """统一读取全部 API 配置（密钥仅返回脱敏状态）"""
    return ok({
        'llm': _llm_settings_dict(),
        'embedding': _embedding_settings_dict(),
        'translation': _translation_settings_dict(),
        'rerank': _rerank_settings_dict(),
        'providers': _providers_dict(),
    })


@router.post("/settings")
def set_settings(req: SettingsRequest):
    """统一保存配置：按块更新，空白密钥保留旧值，未传块保持不变"""
    results = {}

    if req.llm is not None:
        llm_result = _apply_llm_settings(LlmSettingsRequest(**req.llm.model_dump()))
        results['llm'] = llm_result
    if req.embedding is not None:
        emb_result = _apply_embedding_settings(EmbeddingSettingsRequest(**req.embedding.model_dump()))
        results['embedding'] = emb_result
    if req.translation is not None:
        tr_result = _apply_translation_settings(TranslationSettingsRequest(**req.translation.model_dump()))
        results['translation'] = tr_result
    if req.rerank is not None:
        rr_result = _apply_rerank_settings(RerankSettingsRequest(**req.rerank.model_dump()))
        results['rerank'] = rr_result

    return ok(results, message="配置已保存")


@router.post("/settings/test_llm")
def test_llm_connection(req: Optional[LlmSettingsRequest] = None):
    """测试 LLM 连接：发送最小请求验证 Key / 模型 / Base URL 是否可用

    未传参数时使用当前配置；返回成功与否及延迟毫秒。
    """
    import httpx

    if req is not None:
        provider = req.provider.strip() or settings.llm.provider
        api_key = req.api_key.strip() or settings.llm.api_key
        model = req.model.strip() or settings.llm.model
        base_url = req.base_url.strip() or settings.llm.base_url
        try:
            from llm.providers import resolve_provider
            resolved = resolve_provider(provider, api_key, model, base_url)
            api_key, model, base_url = resolved['api_key'], resolved['model'], resolved['base_url']
        except Exception as e:
            return ok({'ok': False, 'message': f'解析提供商失败: {e}'})
    else:
        api_key = settings.llm.api_key
        model = settings.llm.model
        base_url = settings.llm.base_url

    if not model:
        return ok({'ok': False, 'message': '未配置模型名'})
    if not base_url:
        return ok({'ok': False, 'message': '未配置 API Base URL'})
    if not api_key and settings.llm.provider != 'ollama':
        return ok({'ok': False, 'message': '未配置 API Key'})

    url = base_url.rstrip('/') + '/chat/completions'
    payload = {
        'model': model,
        'messages': [{'role': 'user', 'content': 'ping'}],
        'max_tokens': 1,
        'temperature': 0,
        'stream': False,
    }
    headers = {'Content-Type': 'application/json'}
    if api_key:
        headers['Authorization'] = f"Bearer {api_key}"

    t0 = time.time()
    try:
        with httpx.Client(timeout=20) as client:
            resp = client.post(url, json=payload, headers=headers)
        elapsed_ms = int((time.time() - t0) * 1000)
        if resp.status_code < 400:
            return ok({
                'ok': True,
                'status_code': resp.status_code,
                'latency_ms': elapsed_ms,
                'model': model,
                'message': f'连接成功（{elapsed_ms}ms）',
            })
        detail = resp.text[:300]
        return ok({
            'ok': False,
            'status_code': resp.status_code,
            'latency_ms': elapsed_ms,
            'message': f'连接失败（HTTP {resp.status_code}）: {detail}',
        })
    except Exception as e:
        elapsed_ms = int((time.time() - t0) * 1000)
        return ok({
            'ok': False,
            'latency_ms': elapsed_ms,
            'message': f'连接异常: {e}',
        })


# ───────────────────────── 各块更新逻辑（旧端点复用） ─────────────────────────

def _apply_llm_settings(req: LlmSettingsRequest) -> dict:
    provider = req.provider.strip() or settings.llm.provider
    api_key = req.api_key.strip()
    # 留空表示保持当前 Key 不变（与前端 placeholder 说明一致）
    if not api_key:
        api_key = settings.llm.api_key
    model = req.model.strip()
    base_url = req.base_url.strip()

    # V6.1: custom provider 必须由用户自行填写 model 和 base_url，不做兜底
    if provider == "custom":
        if not model:
            raise HTTPException(
                status_code=400,
                detail='自定义模式必须填写"自定义模型名"（custom provider 无默认模型）'
            )
        if not base_url:
            raise HTTPException(
                status_code=400,
                detail='自定义模式必须填写 API Base URL（custom provider 无默认地址）'
            )

    try:
        from llm.providers import resolve_provider
        resolved = resolve_provider(provider, api_key, model, base_url)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f'解析提供商失败: {e}')

    settings.llm.provider = resolved['provider']
    settings.llm.api_key = resolved['api_key']
    settings.llm.model = resolved['model']
    settings.llm.base_url = resolved['base_url']
    if req.temperature is not None:
        settings.llm.temperature = max(0.0, min(2.0, float(req.temperature)))

    # 同步到 os.environ
    if resolved['api_key']:
        os.environ['OPENAI_API_KEY'] = resolved['api_key']
    if resolved['base_url']:
        os.environ['OPENAI_API_BASE'] = resolved['base_url']

    # 持久化到 .env
    try:
        _save_env_settings({
            'LLM_PROVIDER': resolved['provider'],
            'LLM_API_KEY': resolved['api_key'],
            'LLM_MODEL': resolved['model'],
            'LLM_BASE_URL': resolved['base_url'],
            'LLM_TEMPERATURE': str(settings.llm.temperature),
        })
    except Exception as e:
        sys_log.warning("持久化 .env 失败: %s", e, exc_info=True)

    _invalidate_engine_caches()

    return {
        'provider': settings.llm.provider,
        'model': settings.llm.model,
        'base_url': settings.llm.base_url,
    }


def _apply_embedding_settings(req: EmbeddingSettingsRequest) -> dict:
    """保存嵌入 API 设置到 .env

    V6.4: 自动解析 provider 的 base_url/default_model，检测模型变更返回 need_rebuild
    """
    old_signature = _embedding_signature(settings.embedding)

    # 自动解析 provider 的 base_url 和默认模型
    base_url = req.base_url
    model = req.model
    if req.provider:
        try:
            from llm.providers import get_embedding_provider
            p = get_embedding_provider(req.provider)
            if p:
                if not base_url:
                    base_url = p.base_url
                if not model:
                    model = p.default_model
        except Exception:
            pass

    api_key = req.api_key.strip() or settings.embedding.api_key
    settings.embedding.provider = req.provider
    settings.embedding.api_key = api_key
    settings.embedding.base_url = base_url
    settings.embedding.model = model
    settings.embedding.reuse_llm_key = req.reuse_llm_key

    try:
        _save_env_settings({
            'EMBEDDING_MODE': 'api',
            'EMBEDDING_PROVIDER': req.provider,
            'EMBEDDING_API_KEY': api_key,
            'EMBEDDING_BASE_URL': base_url,
            'EMBEDDING_MODEL': model,
            'EMBEDDING_REUSE_LLM_KEY': str(req.reuse_llm_key).lower(),
        })
    except Exception as e:
        sys_log.warning("持久化嵌入配置到 .env 失败: %s", e, exc_info=True)

    new_signature = _embedding_signature(settings.embedding)
    need_rebuild = old_signature != new_signature

    with agent_engine_lock:
        agent_engines.clear()

    return {
        'mode': settings.embedding.mode,
        'available': settings.embedding.available,
        'need_rebuild': need_rebuild,
    }


def _apply_translation_settings(req: TranslationSettingsRequest) -> dict:
    """保存翻译设置；翻译统一复用 LLM API。"""
    settings.translation.target_lang = req.target_lang
    settings.translation.reuse_llm_key = req.reuse_llm_key

    try:
        _save_env_settings({
            'TRANSLATION_MODE': req.mode,
            'TRANSLATION_TARGET_LANG': req.target_lang,
            'TRANSLATION_REUSE_LLM_KEY': str(req.reuse_llm_key).lower(),
        })
    except Exception as e:
        sys_log.warning("持久化翻译配置到 .env 失败: %s", e, exc_info=True)

    return {'mode': settings.translation.mode, 'available': settings.translation.available}


def _apply_rerank_settings(req: RerankSettingsRequest) -> dict:
    """保存 Rerank 精排配置到 .env（阶段 C）"""
    mode = (req.mode or "off").strip().lower()
    if mode not in ("off", "api"):
        raise HTTPException(status_code=400, detail=f'Rerank 模式无效: {req.mode}（可选 off / api）')

    settings.rerank.mode = mode
    if req.api_base.strip():
        settings.rerank.api_base = req.api_base.strip()
    if req.api_key.strip():
        settings.rerank.api_key = req.api_key.strip()
    if req.api_model.strip():
        settings.rerank.api_model = req.api_model.strip()
    if req.top_n > 0:
        settings.rerank.top_n = int(req.top_n)

    try:
        _save_env_settings({
            'RERANK_MODE': settings.rerank.mode,
            'RERANK_API_BASE': settings.rerank.api_base,
            'RERANK_API_KEY': settings.rerank.api_key,
            'RERANK_API_MODEL': settings.rerank.api_model,
            'RERANK_TOP_N': str(settings.rerank.top_n),
        })
    except Exception as e:
        sys_log.warning("持久化 Rerank 配置到 .env 失败: %s", e, exc_info=True)

    return {'mode': settings.rerank.mode, 'available': settings.rerank.available}


# ───────────────────────── 兼容旧端点（统一格式） ─────────────────────────

@router.get("/config")
def get_config():
    """返回 LLM 配置 / 模式 / 特性（统一格式）"""
    return ok({
        'llm_available': settings.llm.available,
        'current_provider': settings.llm.provider,
        'current_model': settings.llm.model,
        'modes': [
            {'id': 'regex', 'name': '快速模式', 'desc': '基于文本模式匹配，速度快'},
            {'id': 'llm', 'name': 'AI智能模式', 'desc': '基于LLM解析，更精准'},
        ],
        'features': [
            '层次化PDF结构解析',
            '分阶段寄存器提取',
            'LLM调用缓存',
            '混合模式（正则+LLM）',
            'Agent知识库（RAG）',
            'AI流式聊天',
        ],
        'llm': _llm_settings_dict(),
    })


@router.post("/config")
def set_config(payload: Dict[str, Any]):
    """兼容旧前端保存：{llm: {apiBase, apiKey, model, temperature}} 或 {llm: LlmSettingsRequest}"""
    llm_payload = payload.get('llm') if isinstance(payload, dict) else None
    if not isinstance(llm_payload, dict):
        raise HTTPException(status_code=400, detail='请求缺少 llm 配置块')

    req = LlmSettingsRequest(
        provider=llm_payload.get('provider', ''),
        api_key=llm_payload.get('apiKey', llm_payload.get('api_key', '')),
        model=llm_payload.get('model', ''),
        base_url=llm_payload.get('apiBase', llm_payload.get('base_url', '')),
        temperature=llm_payload.get('temperature'),
    )
    result = _apply_llm_settings(req)
    return ok(result, message='配置已保存')


@router.get("/llm_settings")
def get_llm_settings():
    """获取当前 LLM 设置（API Key 脱敏）"""
    return ok(_llm_settings_dict())


@router.post("/llm_settings")
def set_llm_settings(req: LlmSettingsRequest):
    result = _apply_llm_settings(req)
    return ok(result, message='LLM 配置已保存')


@router.get("/providers")
def get_all_providers():
    """返回所有 API 提供商（LLM + Embedding + Translation）"""
    try:
        from llm.providers import list_all_providers
        return ok(list_all_providers())
    except Exception as e:
        raise HTTPException(status_code=500, detail=f'加载提供商列表失败: {e}')


@router.get("/embedding_settings")
def get_embedding_settings():
    return ok(_embedding_settings_dict())


@router.post("/embedding_settings")
def set_embedding_settings(req: EmbeddingSettingsRequest):
    result = _apply_embedding_settings(req)
    return ok(result, message='嵌入配置已保存')


@router.get("/translation_settings")
def get_translation_settings():
    return ok(_translation_settings_dict())


@router.post("/translation_settings")
def set_translation_settings(req: TranslationSettingsRequest):
    result = _apply_translation_settings(req)
    return ok(result, message='翻译配置已保存')
