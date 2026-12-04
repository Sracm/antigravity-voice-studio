# -*- coding: utf-8 -*-
"""
Gemini Live API (Modo "Dot" — Áudio Nativo Bidirecional em Tempo Real).

Usa o fluxo oficial recomendado com Ephemeral Tokens (`v1beta/auth_tokens`):
- A `GEMINI_API_KEY` fica protegida exclusivamente no servidor (env ou SQLite `app_settings`).
- O servidor gera um token efêmero de uso único (`uses: 1`, validade 30min) travado no modelo
  `models/gemini-3.8-live` com voz humana nativa, transcrição ao vivo e ferramenta assíncrona
  `construir_projeto_antigravity` (`behavior: NON_BLOCKING`).
- O navegador conecta direto via WebSocket em `BidiGenerateContentConstrained?access_token=...`
  para latência sub-segundo e interrupção natural (barge-in).
"""
import datetime
import os
import requests

from .database import obter_config, salvar_config
from .conversacao_engine import _montar_system

LIVE_MODEL = "models/gemini-3.8-live"
LIVE_VOICES = ("Aoede", "Kore", "Puck", "Fenrir", "Charon", "Zephyr")


def obter_gemini_api_key() -> str:
    env_key = (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip()
    if env_key:
        return env_key
    return obter_config("GEMINI_API_KEY").strip()


def salvar_gemini_api_key(chave: str):
    salvar_config("GEMINI_API_KEY", (chave or "").strip())


def tem_gemini_live_ativo() -> bool:
    return bool(obter_gemini_api_key())


def criar_token_efemero_live(
    projeto: str,
    novo_projeto: bool,
    estilo: str = "brainstorm",
    voz: str = "Aoede",
) -> dict:
    api_key = obter_gemini_api_key()
    if not api_key:
        return {
            "ok": False,
            "precisa_chave": True,
            "erro": "Configure sua GEMINI_API_KEY gratuita (Google AI Studio) para ativar o Modo Dot em tempo real.",
        }

    voice_name = voz if voz in LIVE_VOICES else "Aoede"
    now = datetime.datetime.now(tz=datetime.timezone.utc)
    expire_time = (now + datetime.timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    new_session_expire = (now + datetime.timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%M:%SZ")

    sys_text = (
        _montar_system(projeto, novo_projeto, estilo)
        + "\n\nREGRAS ESPECIAIS DO MODO DOT AO VIVO:\n"
        "- Você está numa ligação de voz em tempo real em português do Brasil com o Antonio.\n"
        "- Fale de forma ultra natural, espontânea, calorosa e humana (como um sócio criativo conversando de verdade).\n"
        "- Dê ideias melhores, faça perguntas inteligentes e debata soluções antes de construir.\n"
        "- Quando o Antonio aprovar e pedir claramente para montar/construir o projeto (ex: 'pode montar', 'manda ver', 'constrói agora'), "
        "CHAME imediatamente a função `construir_projeto_antigravity` passando o resumo completo de tudo que vocês combinaram!"
    )

    body = {
        "uses": 1,
        "expireTime": expire_time,
        "newSessionExpireTime": new_session_expire,
        "liveConnectConstraints": {
            "model": LIVE_MODEL,
            "config": {
                "responseModalities": ["AUDIO"],
                "sessionResumption": {},
                "speechConfig": {
                    "voiceConfig": {
                        "prebuiltVoiceConfig": {
                            "voiceName": voice_name,
                        }
                    }
                },
                "inputAudioTranscription": {},
                "outputAudioTranscription": {},
                "systemInstruction": {
                    "parts": [{"text": sys_text}]
                },
                "tools": [
                    {
                        "functionDeclarations": [
                            {
                                "name": "construir_projeto_antigravity",
                                "description": (
                                    "Aciona o Google Antigravity para construir ou atualizar o projeto combinado "
                                    "na conversa de voz. Chame somente quando o Antonio confirmar que quer montar/executar."
                                ),
                                "behavior": "NON_BLOCKING",
                                "parameters": {
                                    "type": "OBJECT",
                                    "properties": {
                                        "briefing_completo": {
                                            "type": "STRING",
                                            "description": "Resumo técnico e funcional completo de tudo que foi alinhado na conversa para o Antigravity construir.",
                                        },
                                        "nome_projeto": {
                                            "type": "STRING",
                                            "description": "Nome da pasta do projeto (opcional; mantém o projeto selecionado se vazio).",
                                        },
                                    },
                                    "required": ["briefing_completo"],
                                },
                            }
                        ]
                    }
                ],
            },
        },
    }

    try:
        resp = requests.post(
            "https://generativelanguage.googleapis.com/v1beta/auth_tokens",
            headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
            json=body,
            timeout=12,
        )
        if not resp.ok:
            return {
                "ok": False,
                "erro": f"Gemini API recusou o token efêmero (HTTP {resp.status_code}): {resp.text[:240]}",
            }
        data = resp.json()
        token_name = data.get("name") or ""
        if not token_name:
            return {"ok": False, "erro": "Resposta sem token efêmero da Gemini API."}

        ws_url = (
            "wss://generativelanguage.googleapis.com/ws/"
            "google.ai.generativelanguage.v1beta.GenerativeService."
            f"BidiGenerateContentConstrained?access_token={token_name}"
        )
        return {
            "ok": True,
            "model": LIVE_MODEL,
            "voice": voice_name,
            "ws_url": ws_url,
        }
    except Exception as e:
        return {"ok": False, "erro": f"Erro ao gerar token Gemini Live: {e}"}
