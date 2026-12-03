"""iTALK 模型与接口配置。

三段配置，与 .env 中的 [ASR] / [OMNI] / [TEXT] 一一对应：

- ASR  : StepFun 音频转写（上传音频文件，一次性返回完整结果，非流式）
- OMNI : 多模态模型，用于 M09 / M20 等关卡的语气、真诚度、情绪感染力诊断
- TEXT : 文本评估 LLM，用于 WSN / BLUF 结构拆解与 JSON 结构化评分

密钥只从环境变量读取，本文件可安全提交到版本库。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

_ENV_PATH = Path(__file__).resolve().parent / ".env"


def _load_dotenv(path: Path = _ENV_PATH) -> None:
    """轻量 .env 加载：已有环境变量优先，不覆盖。装过 python-dotenv 就用它。"""
    try:
        from dotenv import load_dotenv  # type: ignore

        load_dotenv(path, override=False)
        return
    except ImportError:
        pass

    if not path.exists():
        return

    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip("'\"")
        if key and key not in os.environ:
            os.environ[key] = value


_load_dotenv()


def _get(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


@dataclass(frozen=True)
class ASRConfig:
    """StepFun 语音转写：multipart 上传音频，一次性返回完整文本。"""

    base_url: str
    api_key: str
    path: str
    model: str

    @property
    def endpoint(self) -> str:
        return f"{self.base_url.rstrip('/')}/{self.path.lstrip('/')}"


@dataclass(frozen=True)
class LLMConfig:
    """OpenAI 兼容的 Chat Completions 接口。"""

    base_url: str
    api_key: str
    model: str


# --- ASR 语音识别（StepFun 音频转写）---
asr_api_url = _get("ASR_BASE_URL", "https://api.stepfun.com/v1")
asr_api_key = _get("ASR_API_KEY")
asr_model = _get("ASR_MODEL", "stepaudio-2.5-asr")

# --- OMNI 多模态模型 ---
omni_api_url = _get("OMNI_BASE_URL", "https://openclaw.sany.com.cn/v1")
omni_api_key = _get("OMNI_API_KEY")
omni_model = _get("OMNI_MODEL", "qwen3.8-omni-flash")

# --- TEXT 文本评估模型 ---
text_api_url = _get("TEXT_BASE_URL", "https://openclaw.sany.com.cn/v1")
text_api_key = _get("TEXT_API_KEY")
text_model = _get("TEXT_MODEL", "deepseek-v4.1-flash")


asr = ASRConfig(
    base_url=asr_api_url,
    api_key=asr_api_key,
    path=_get("ASR_TRANSCRIPTIONS_PATH", "/audio/transcriptions"),
    model=asr_model,
)

omni = LLMConfig(base_url=omni_api_url, api_key=omni_api_key, model=omni_model)

text = LLMConfig(base_url=text_api_url, api_key=text_api_key, model=text_model)


def missing_keys() -> list[str]:
    """返回尚未配置的密钥变量名，便于启动时自检。"""
    pairs = (
        ("ASR_API_KEY", asr_api_key),
        ("OMNI_API_KEY", omni_api_key),
        ("TEXT_API_KEY", text_api_key),
    )
    return [name for name, value in pairs if not value]


if __name__ == "__main__":
    print(f"[ASR ] {asr.model:<22} POST {asr.endpoint}")
    print(f"[OMNI] {omni.model:<22} {omni.base_url}")
    print(f"[TEXT] {text.model:<22} {text.base_url}")
    pending = missing_keys()
    print("\n缺失密钥: " + (", ".join(pending) if pending else "无，配置完整"))