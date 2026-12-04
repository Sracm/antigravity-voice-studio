# -*- coding: utf-8 -*-
"""
ANTIGRAVITY VOICE STUDIO — WORKER DO NOTEBOOK (Ponte 24/7 com a Fila na Nuvem)

Como funciona:
1. Roda no seu notebook (iniciado automaticamente pelo comando `\voz` dentro do Antigravity).
2. Envia heartbeat a cada 5s para o servidor na nuvem (Render) informando que seu notebook está
   ONLINE + sincronizando a lista atual dos seus projetos em PROJETOS\ e conversas recentes.
3. Sempre que houver um comando de voz `NA_FILA` (falado agora ou enquanto o notebook estava
   desligado!), puxa automaticamente o comando, cria a conversa real no seu Antigravity via
   ConversationService/CreateConversation e transmite o progresso + resposta final de volta
   para a nuvem (aparecendo na tela do seu celular e no WhatsApp/n8n!).
"""
import os
import socket
import sys
import threading
import time
import requests
from dotenv import load_dotenv

load_dotenv()

from app.antigravity_bridge import (
    status_motor_antigravity,
    listar_projetos_existentes,
    listar_conversas_recentes,
    disparar_no_antigravity,
    consultar_conversa_antigravity,
    ler_ultima_resposta_transcript,
)

CLOUD_URL = (os.getenv("CLOUD_VOICE_URL") or "https://antigravity-voice-studio.onrender.com").rstrip("/")
VOICE_TOKEN = (os.getenv("VOICE_WEBHOOK_TOKEN") or "voice-studio-secret-2026").strip()
POLL_INTERVAL = float(os.getenv("WORKER_POLL_SECONDS", "4"))


def _headers() -> dict:
    return {
        "Content-Type": "application/json",
        "X-Voice-Token": VOICE_TOKEN,
        "ngrok-skip-browser-warning": "1",
    }


def _reportar_job_nuvem(job_id: int, payload: dict):
    try:
        requests.post(f"{CLOUD_URL}/api/worker/update/{job_id}", headers=_headers(), json=payload, timeout=12)
    except Exception as e:
        print(f"[WORKER] Falha ao atualizar job #{job_id} na nuvem: {e}", flush=True)


def _executar_e_monitorar_job(job: dict):
    job_id = job["id"]
    projeto = job["projeto"]
    novo_projeto = bool(job.get("novo_projeto"))
    prompt_voz = job["prompt_voz"]
    modelo = job.get("modelo") or "pro"
    origem = job.get("origem") or "CLOUD_QUEUE"

    print(f"[WORKER] 🚀 Puxou Job #{job_id} ({origem}) -> Projeto: {projeto} | Prompt: {prompt_voz[:70]}", flush=True)

    res = disparar_no_antigravity(
        projeto=projeto,
        novo_projeto=novo_projeto,
        prompt_voz=prompt_voz,
        modelo=modelo,
        origem=origem,
    )
    if not res.get("ok"):
        _reportar_job_nuvem(job_id, {
            "status": "ERRO",
            "run_state": "RUN_STATE_IDLE",
            "resposta_final": f"Erro ao acionar Antigravity local: {res.get('erro')}",
        })
        print(f"[WORKER] ❌ Erro Job #{job_id}: {res.get('erro')}", flush=True)
        return

    conv_id = res["conversation_id"]
    _reportar_job_nuvem(job_id, {
        "conversation_id": conv_id,
        "engine_usado": res.get("engine", "ANTIGRAVITY_LS"),
        "status": "EXECUTANDO",
        "run_state": res.get("run_state", "RUN_STATE_RUNNING"),
    })
    print(f"[WORKER] ✅ Job #{job_id} aberto no Antigravity (conversation_id={conv_id})", flush=True)

    # Monitora até concluir e vai atualizando a nuvem ao vivo!
    inicio = time.time()
    ultimo_snap = ""
    while time.time() - inicio < 900:  # até 15 minutos
        time.sleep(4)
        conv = consultar_conversa_antigravity(conv_id)
        if not conv:
            continue
        st = conv.get("state") or {}
        run_state = st.get("runState") or "RUN_STATE_RUNNING"
        summary = st.get("summary") or ""
        trans = ler_ultima_resposta_transcript(conv_id)
        done = run_state == "RUN_STATE_IDLE"

        snap = f"{run_state}|{len(trans['acoes'])}|{len(trans['resposta'])}"
        if snap != ultimo_snap or done:
            ultimo_snap = snap
            _reportar_job_nuvem(job_id, {
                "status": "CONCLUIDO" if done else "EXECUTANDO",
                "run_state": run_state,
                "resumo_agente": summary,
                "resposta_final": trans["resposta"] or summary,
                "acoes_recentes": trans["acoes"],
            })

        if done:
            print(f"[WORKER] 🎉 Job #{job_id} CONCLUÍDO e sincronizado com a nuvem!", flush=True)
            cb = (job.get("callback_url") or os.getenv("N8N_CALLBACK_WEBHOOK_URL") or "").strip()
            if cb:
                try:
                    requests.post(
                        cb,
                        json={
                            "evento": "antigravity_job_concluido",
                            "job_id": job_id,
                            "projeto": projeto,
                            "origem": origem,
                            "remetente": job.get("remetente", ""),
                            "prompt_voz": prompt_voz,
                            "conversation_id": conv_id,
                            "resumo": summary,
                            "resposta_final": trans["resposta"] or summary or "Concluído!",
                        },
                        timeout=10,
                    )
                    _reportar_job_nuvem(job_id, {"callback_enviado": 1})
                except Exception:
                    pass
            return


def main():
    hostname = socket.gethostname()
    print(f"[WORKER] 🔌 Conectando Notebook ({hostname}) -> Fila na Nuvem: {CLOUD_URL}", flush=True)
    ciclo = 0
    while True:
        try:
            # 1) Envia heartbeat + lista de projetos + conversas a cada 2 ciclos (~8s)
            if ciclo % 2 == 0:
                st = status_motor_antigravity()
                projs = listar_projetos_existentes()
                convs = listar_conversas_recentes(8)
                r_hb = requests.post(
                    f"{CLOUD_URL}/api/worker/heartbeat",
                    headers=_headers(),
                    json={
                        "hostname": hostname,
                        "motor_ativo": st["motor_ativo"],
                        "ls_online": st["ls_online"],
                        "projetos": projs,
                        "conversas": convs,
                    },
                    timeout=12,
                )
                if ciclo == 0:
                    print(f"[WORKER] 💓 Heartbeat inicial HTTP {r_hb.status_code} | LS_ONLINE={st['ls_online']} | Projetos={len(projs)}", flush=True)

            # 2) Verifica se há algum comando de voz `NA_FILA` esperando execução!
            r_next = requests.post(f"{CLOUD_URL}/api/worker/next", headers=_headers(), json={}, timeout=12)
            if r_next.ok:
                job = (r_next.json() or {}).get("job")
                if job:
                    t = threading.Thread(target=_executar_e_monitorar_job, args=(job,), daemon=True)
                    t.start()
        except Exception as e:
            if ciclo % 10 == 0:
                print(f"[WORKER] Aguardando nuvem ({CLOUD_URL}): {e}", flush=True)

        ciclo += 1
        time.sleep(POLL_INTERVAL)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1].startswith("http"):
        CLOUD_URL = sys.argv[1].rstrip("/")
    main()
