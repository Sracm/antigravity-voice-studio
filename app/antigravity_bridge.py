# -*- coding: utf-8 -*-
import json
import os
import re
import threading
import time
import requests

from .database import atualizar_job, obter_job

DEFAULT_PROJETOS_ROOT = r"c:\Users\amello\OneDrive - MQHAIR\T.I\PROJETOS BI\ANTIGRAVITY\PROJETOS"
BRAIN_DIR = os.path.join(os.path.expanduser("~"), ".gemini", "antigravity", "brain")


def get_projetos_root() -> str:
    return os.getenv("PROJETOS_ROOT", DEFAULT_PROJETOS_ROOT).strip()


def sanitizar_nome_projeto(nome: str) -> str:
    limpo = re.sub(r"[^A-Za-z0-9_\-]", "_", (nome or "").strip()).strip("_")
    return limpo[:60] or "NOVO_PROJETO_VOZ"


def listar_projetos_existentes() -> list[dict]:
    root = get_projetos_root()
    if not os.path.isdir(root):
        return []
    itens = []
    for entry in sorted(os.scandir(root), key=lambda e: e.name.lower()):
        if entry.is_dir() and not entry.name.startswith("."):
            tem_py = os.path.isfile(os.path.join(entry.path, "run.py")) or os.path.isfile(os.path.join(entry.path, "app.py"))
            tem_html = os.path.isfile(os.path.join(entry.path, "index.html"))
            itens.append({
                "nome": entry.name,
                "tipo": "Python/Flask" if tem_py else ("Web/HTML" if tem_html else "Projeto"),
            })
    return itens


def status_motor_antigravity() -> dict:
    addr = (os.getenv("ANTIGRAVITY_LS_ADDRESS") or "").strip()
    csrf = (os.getenv("ANTIGRAVITY_CSRF_TOKEN") or "").strip()
    proj = (os.getenv("ANTIGRAVITY_PROJECT_ID") or "").strip()

    sdk_ok = False
    try:
        __import__("google.antigravity")
        sdk_ok = True
    except Exception:
        sdk_ok = False

    ls_online = False
    if addr and csrf:
        try:
            r = requests.post(
                f"http://{addr}/product.v1.ConversationService/ListConversations",
                headers=_ls_headers(csrf),
                json={"pageSize": 1, "includeArchived": False},
                timeout=3,
            )
            ls_online = r.status_code == 200
        except Exception:
            ls_online = False

    return {
        "ls_online": ls_online,
        "tem_project_id": bool(proj),
        "sdk_instalado": sdk_ok,
        "motor_ativo": "Antigravity Native (ConversationService)" if ls_online else (
            "Antigravity Python SDK" if sdk_ok else "Modo Fila Offline"
        ),
    }


def _ls_headers(csrf: str) -> dict:
    return {
        "Content-Type": "application/json",
        "Connect-Protocol-Version": "1",
        "x-antigravity-csrf-token": csrf,
    }


def _montar_prompt_completo(projeto: str, novo_projeto: bool, prompt_voz: str, origem: str) -> str:
    root = get_projetos_root()
    pasta_alvo = os.path.join(root, projeto)
    acao = (
        f"CRIE um novo projeto completo na pasta `{pasta_alvo}`."
        if novo_projeto
        else f"TRABALHE no projeto existente localizado em `{pasta_alvo}`."
    )
    return (
        f"[COMANDO POR VOZ VIA {origem} — ANTIGRAVITY VOICE STUDIO]\n"
        f"{acao}\n\n"
        f"Instrução falada pelo usuário:\n"
        f"\"\"\"\n{prompt_voz.strip()}\n\"\"\"\n\n"
        f"Regras de execução:\n"
        f"1. Execute diretamente (crie/edite os arquivos necessários dentro de `{pasta_alvo}`), teste se está rodando sem erros e informe o link local (e/ou resumo claro) no final.\n"
        f"2. Seja objetivo na resposta final para leitura confortável na tela do celular ou WhatsApp."
    )


def disparar_no_antigravity(
    projeto: str,
    novo_projeto: bool,
    prompt_voz: str,
    modelo: str = "pro",
    origem: str = "PWA",
) -> dict:
    """
    Dispara uma conversa real no Google Antigravity rodando na máquina via
    ConversationService/CreateConversation (documentado na skill oficial `conversations`).
    """
    addr = (os.getenv("ANTIGRAVITY_LS_ADDRESS") or "").strip()
    csrf = (os.getenv("ANTIGRAVITY_CSRF_TOKEN") or "").strip()
    project_id = (os.getenv("ANTIGRAVITY_PROJECT_ID") or "").strip()

    if not addr or not csrf:
        return {
            "ok": False,
            "erro": "Servidor do Antigravity não detectado nas variáveis de ambiente. Inicie o Voice Studio a partir do terminal do Antigravity ou instale o SDK `google-antigravity`.",
        }

    modelo_valido = modelo if modelo in ("pro", "flash", "flash_lite") else "pro"
    titulo_curto = (prompt_voz.strip()[:52] + "...") if len(prompt_voz.strip()) > 52 else prompt_voz.strip()
    titulo = f"🎤 [{projeto}] {titulo_curto}"
    prompt_completo = _montar_prompt_completo(projeto, novo_projeto, prompt_voz, origem)

    payload = {
        "title": titulo,
        "model": modelo_valido,
        "tags": ["voice-studio", origem.lower()],
        "prompt": [{"text": prompt_completo}],
    }
    if project_id:
        payload["projectId"] = project_id

    try:
        resp = requests.post(
            f"http://{addr}/product.v1.ConversationService/CreateConversation",
            headers=_ls_headers(csrf),
            json=payload,
            timeout=15,
        )
        if not resp.ok:
            return {"ok": False, "erro": f"Antigravity retornou HTTP {resp.status_code}: {resp.text[:200]}"}

        data = resp.json()
        conv = data.get("conversation", {})
        conv_id = conv.get("id", "")
        run_state = (conv.get("state") or {}).get("runState", "RUN_STATE_RUNNING")
        return {
            "ok": True,
            "conversation_id": conv_id,
            "run_state": run_state,
            "engine": "ANTIGRAVITY_LS",
            "title": titulo,
        }
    except Exception as e:
        return {"ok": False, "erro": f"Falha ao contatar Antigravity local: {e}"}


def consultar_conversa_antigravity(conversation_id: str) -> dict | None:
    addr = (os.getenv("ANTIGRAVITY_LS_ADDRESS") or "").strip()
    csrf = (os.getenv("ANTIGRAVITY_CSRF_TOKEN") or "").strip()
    if not addr or not csrf or not conversation_id:
        return None
    try:
        resp = requests.post(
            f"http://{addr}/product.v1.ConversationService/GetConversation",
            headers=_ls_headers(csrf),
            json={"conversationId": conversation_id},
            timeout=8,
        )
        if resp.ok:
            return resp.json()
    except Exception:
        pass
    return None


def listar_conversas_recentes(limite: int = 10) -> list[dict]:
    addr = (os.getenv("ANTIGRAVITY_LS_ADDRESS") or "").strip()
    csrf = (os.getenv("ANTIGRAVITY_CSRF_TOKEN") or "").strip()
    if not addr or not csrf:
        return []
    try:
        resp = requests.post(
            f"http://{addr}/product.v1.ConversationService/ListConversations",
            headers=_ls_headers(csrf),
            json={"pageSize": limite, "includeArchived": False},
            timeout=6,
        )
        if not resp.ok:
            return []
        convs = resp.json().get("conversations", [])
        saida = []
        for c in convs:
            ann = c.get("annotations") or {}
            st = c.get("state") or {}
            saida.append({
                "id": c.get("id", ""),
                "titulo": ann.get("title") or st.get("summary") or "Conversa sem título",
                "run_state": st.get("runState", "RUN_STATE_IDLE"),
                "update_time": st.get("updateTime", ""),
            })
        return saida
    except Exception:
        return []


def ler_ultima_resposta_transcript(conversation_id: str) -> dict:
    """
    Lê de forma segura os últimos eventos (`PLANNER_RESPONSE` e `tool_calls`) e a resposta
    mais recente do assistente em `<appDataDir>/brain/<conversation-id>/.system_generated/logs/transcript.jsonl`.
    """
    if not conversation_id or not re.match(r"^[A-Za-z0-9\-]+$", conversation_id):
        return {"resposta": "", "acoes": []}

    path = os.path.join(BRAIN_DIR, conversation_id, ".system_generated", "logs", "transcript.jsonl")
    if not os.path.isfile(path):
        return {"resposta": "", "acoes": []}

    ultima_resposta = ""
    acoes = []
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except Exception:
                    continue

                ev_type = str(ev.get("type") or "").upper()
                ev_source = str(ev.get("source") or "").upper()

                # Captura chamadas reais de ferramentas (`tool_calls: [{"name": "write_file", ...}]`)
                tcalls = ev.get("tool_calls")
                if isinstance(tcalls, list):
                    for tc in tcalls:
                        tname = (tc.get("name") or "") if isinstance(tc, dict) else ""
                        if tname and tname not in ("update_focus", "update_steps"):
                            acoes.append(tname)

                # Captura a resposta visível oficial do Antigravity (`PLANNER_RESPONSE` com `content`)
                if ev_type == "PLANNER_RESPONSE" and ev_source == "MODEL":
                    content = (ev.get("content") or "").strip()
                    if content:
                        ultima_resposta = content[:4000]
    except Exception:
        pass

    return {"resposta": ultima_resposta, "acoes": acoes[-10:]}


def sincronizar_job_com_antigravity(job_id: int) -> dict | None:
    job = obter_job(job_id)
    if not job or not job.get("conversation_id"):
        return job

    conv = consultar_conversa_antigravity(job["conversation_id"])
    if not conv:
        return job

    st = conv.get("state") or {}
    run_state = st.get("runState") or job.get("run_state") or "RUN_STATE_RUNNING"
    summary = st.get("summary") or job.get("resumo_agente") or ""
    trans = ler_ultima_resposta_transcript(job["conversation_id"])

    novo_status = "CONCLUIDO" if run_state == "RUN_STATE_IDLE" else "EXECUTANDO"
    resposta_final = trans["resposta"] or job.get("resposta_final") or ""

    atualizar_job(
        job_id,
        status=novo_status,
        run_state=run_state,
        resumo_agente=summary,
        resposta_final=resposta_final,
    )
    job_atualizado = obter_job(job_id)
    job_atualizado["acoes_recentes"] = trans["acoes"]
    return job_atualizado


def iniciar_monitor_callback_n8n(job_id: int):
    """
    Thread leve em segundo plano: monitora o job até o Antigravity concluir (`RUN_STATE_IDLE`)
    e dispara o webhook de resposta para o n8n (que envia o retorno no WhatsApp/Telegram!).
    """
    def _worker():
        inicio = time.time()
        while time.time() - inicio < 600:  # até 10 min
            time.sleep(5)
            job = sincronizar_job_com_antigravity(job_id)
            if not job:
                return
            if job.get("run_state") == "RUN_STATE_IDLE":
                cb = (job.get("callback_url") or os.getenv("N8N_CALLBACK_WEBHOOK_URL") or "").strip()
                if cb and not job.get("callback_enviado"):
                    try:
                        requests.post(
                            cb,
                            json={
                                "evento": "antigravity_job_concluido",
                                "job_id": job["id"],
                                "projeto": job["projeto"],
                                "origem": job["origem"],
                                "remetente": job["remetente"],
                                "prompt_voz": job["prompt_voz"],
                                "conversation_id": job["conversation_id"],
                                "resumo": job["resumo_agente"] or "Tarefa concluída pelo Antigravity!",
                                "resposta_final": job["resposta_final"] or job["resumo_agente"] or "Projeto atualizado com sucesso no Antigravity.",
                            },
                            timeout=10,
                        )
                        atualizar_job(job_id, callback_enviado=1)
                    except Exception:
                        pass
                return

    t = threading.Thread(target=_worker, daemon=True)
    t.start()
