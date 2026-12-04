# -*- coding: utf-8 -*-
"""
Motor de Voz Natural em Português do Brasil (Multi-Camadas, Zero Voz Robótica):
1. ElevenLabs / OpenAI TTS (se chave configurada no .env / Render)
2. Microsoft Azure Neural Voices via edge-tts (gratuito, qualidade humana realista — funciona direto no Render/4G)
   - pt-BR-ThalitaMultilingualNeural (Natural expressiva)
   - pt-BR-AntonioNeural (Masculina natural)
   - pt-BR-FranciscaNeural (Feminina natural)
3. Google Brazilian Portuguese TTS via gTTS (HTTPS padrão, passa em qualquer firewall corporativo)
"""
import asyncio
import io
import os
import re
import requests

VOZES_DISPONIVEIS = {
    "thalita": "pt-BR-ThalitaMultilingualNeural",
    "antonio": "pt-BR-AntonioNeural",
    "francisca": "pt-BR-FranciscaNeural",
}


def limpar_texto_para_fala(texto: str) -> str:
    """Remove markdown, símbolos técnicos e URLs para a fala soar 100% humana."""
    t = texto or ""
    t = re.sub(r"```[\s\S]*?```", " ", t)
    t = re.sub(r"https?://\S+", "o link na tela", t)
    t = re.sub(r"[`*_#>~|•▪■□●○◆◇🚀🎤🟢🟡🔴🟣💬📋⚡✅❌☁️💻📲📱🔗📁🎯]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t[:1400]


def _tts_elevenlabs(texto: str) -> bytes | None:
    key = (os.getenv("ELEVENLABS_API_KEY") or "").strip()
    if not key:
        return None
    voice_id = (os.getenv("ELEVENLABS_VOICE_ID") or "pNInz6obpgDQGcFmaJgB").strip()
    try:
        r = requests.post(
            f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}",
            headers={"xi-api-key": key, "Content-Type": "application/json", "Accept": "audio/mpeg"},
            json={
                "text": texto,
                "model_id": "eleven_multilingual_v2",
                "voice_settings": {"stability": 0.45, "similarity_boost": 0.78},
            },
            timeout=12,
        )
        if r.ok and len(r.content) > 500:
            return r.content
    except Exception:
        pass
    return None


def _tts_openai(texto: str, voz_chave: str) -> bytes | None:
    key = (os.getenv("OPENAI_API_KEY") or "").strip()
    if not key:
        return None
    voice = "onyx" if voz_chave == "antonio" else "nova"
    try:
        r = requests.post(
            "https://api.openai.com/v1/audio/speech",
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            json={"model": "gpt-4o-mini-tts", "voice": voice, "input": texto, "response_format": "mp3"},
            timeout=12,
        )
        if r.ok and len(r.content) > 500:
            return r.content
    except Exception:
        pass
    return None


def _tts_edge_neural(texto: str, voz_chave: str) -> bytes | None:
    if (os.getenv("DISABLE_EDGE_TTS") or "").strip() == "1":
        return None
    try:
        import edge_tts
    except Exception:
        return None

    voice_name = VOZES_DISPONIVEIS.get(voz_chave, "pt-BR-ThalitaMultilingualNeural")

    async def _run():
        buf = bytearray()
        comm = edge_tts.Communicate(
            texto,
            voice_name,
            rate="+0%",
            connect_timeout=10,
            receive_timeout=18,
        )
        async for chunk in comm.stream():
            if chunk["type"] == "audio":
                buf.extend(chunk["data"])
        return bytes(buf)

    try:
        loop = asyncio.new_event_loop()
        try:
            audio = loop.run_until_complete(asyncio.wait_for(_run(), timeout=18.0))
            if audio and len(audio) > 500:
                return audio
        finally:
            loop.close()
    except Exception:
        pass
    return None


def _tts_gtts_br(texto: str) -> bytes | None:
    try:
        from gtts import gTTS
        buf = io.BytesIO()
        gTTS(text=texto, lang="pt", tld="com.br", slow=False).write_to_fp(buf)
        data = buf.getvalue()
        if data and len(data) > 500:
            return data
    except Exception:
        pass
    return None


def sintetizar_voz_natural(texto: str, voz: str = "thalita") -> tuple[bytes | None, str]:
    """
    Gera MP3 natural em PT-BR com fallback automático e retorna (mp3_bytes, engine_name).
    """
    limpo = limpar_texto_para_fala(texto)
    if not limpo:
        return None, "vazio"

    voz_key = (voz or "thalita").strip().lower()

    for nome, fn in [
        ("elevenlabs", lambda: _tts_elevenlabs(limpo)),
        ("openai_tts", lambda: _tts_openai(limpo, voz_key)),
        ("edge_neural", lambda: _tts_edge_neural(limpo, voz_key)),
        ("gtts_br", lambda: _tts_gtts_br(limpo)),
    ]:
        audio = fn()
        if audio:
            return audio, nome

    return None, "browser_fallback"
