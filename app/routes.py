# -*- coding: utf-8 -*-
import os
import re
from functools import wraps
from flask import (
    Blueprint, render_template, request, redirect, url_for,
    session, jsonify, send_from_directory, current_app, Response
)

from .database import (
    criar_job, listar_jobs, obter_job, atualizar_job,
    pegar_proximo_job_na_fila, salvar_heartbeat_worker, obter_estado_worker,
    salvar_mensagem_conversa, listar_mensagens_conversa, limpar_conversa_projeto
)
from .voice_tts import sintetizar_voz_natural
from .conversacao_engine import gerar_resposta_conversa, consolidar_briefing_da_conversa
from .gemini_live_service import (
    criar_token_efemero_live,
    salvar_gemini_api_key,
    tem_gemini_live_ativo,
)
from .antigravity_bridge import (
    listar_projetos_existentes,
    sanitizar_nome_projeto,
    status_motor_antigravity,
    disparar_no_antigravity,
    sincronizar_job_com_antigravity,
    listar_conversas_recentes,
    iniciar_monitor_callback_n8n,
)

bp = Blueprint("voice", __name__)


def _get_pin() -> str:
    return (os.getenv("VOICE_STUDIO_PIN") or "2026").strip()


def _get_webhook_token() -> str:
    return (os.getenv("VOICE_WEBHOOK_TOKEN") or "voice-studio-secret-2026").strip()


def _is_cloud_mode() -> bool:
    mode = (os.getenv("VOICE_MODE") or "").strip().lower()
    if mode == "cloud":
        return True
    if mode == "local":
        return False
    # Auto-detecta Render ou ausência de ANTIGRAVITY_LS_ADDRESS local
    return bool(os.getenv("RENDER")) or not bool((os.getenv("ANTIGRAVITY_LS_ADDRESS") or "").strip())


def _token_valido(req, data=None) -> bool:
    data = data or {}
    token_enviado = (
        req.headers.get("X-Voice-Token")
        or req.args.get("token")
        or data.get("token")
        or ""
    ).strip()
    return token_enviado == _get_webhook_token()


def pin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("voice_auth"):
            if request.path.startswith("/api/"):
                return jsonify({"ok": False, "erro": "Sessão bloqueada. Faça login com o PIN."}), 401
            return redirect(url_for("voice.login"))
        return fn(*args, **kwargs)
    return wrapper


def _status_unificado() -> tuple[dict, list[dict], list[dict]]:
    """
    Retorna (status_motor, projetos, conversas) tanto no modo Local quanto no modo Nuvem (Render).
    """
    if not _is_cloud_mode():
        st = status_motor_antigravity()
        st["modo"] = "LOCAL"
        st["notebook_online"] = st["ls_online"]
        st["label_status"] = "Notebook Online · Execução Imediata" if st["ls_online"] else "Fila Pronta · Aguardando Antigravity"
        return st, listar_projetos_existentes(), listar_conversas_recentes(8)

    wk = obter_estado_worker()
    projetos = wk["projetos"] or [
        {"nome": "PROJETO_WAGNER", "tipo": "Python/Flask"},
        {"nome": "MEU_BARBEIRO_COM", "tipo": "Python/Flask"},
        {"nome": "CRM_COSMETICOS_CASHBACK", "tipo": "Python/Flask"},
        {"nome": "ANTIGRAVITY_VOICE_STUDIO", "tipo": "Python/Flask"},
    ]
    st = {
        "modo": "CLOUD_QUEUE",
        "ls_online": wk["online"],
        "notebook_online": wk["online"],
        "hostname": wk["hostname"],
        "ultimo_heartbeat": wk["ultimo_heartbeat"],
        "motor_ativo": (
            f"Notebook Online ({wk['hostname']})" if wk["online"]
            else "Fila na Nuvem 24/7 (Notebook Offline)"
        ),
        "label_status": (
            "🟢 Notebook Online · Execução Imediata" if wk["online"]
            else "🟡 Notebook Offline · Pedidos salvos na Fila da Nuvem"
        ),
    }
    return st, projetos, wk["conversas"]


def _detectar_projeto_no_texto(texto: str, projetos_existentes: list[dict]) -> tuple[str, bool]:
    low = (texto or "").lower()
    for p in projetos_existentes:
        nome = p["nome"]
        variantes = {nome.lower(), nome.lower().replace("_", " "), nome.lower().replace("-", " ")}
        for v in variantes:
            if len(v) >= 4 and v in low:
                return nome, False

    m = re.search(r"(?:novo projeto|projeto chamado|criar projeto)\s+([A-Za-zÀ-ÿ0-9_\- ]{3,35})", texto or "", re.IGNORECASE)
    if m:
        raw = m.group(1).strip().split(" com ")[0].split(" para ")[0].strip()
        return sanitizar_nome_projeto(raw.upper().replace(" ", "_")), True

    return "PROJETO_WAGNER", False


def _enfileirar_ou_executar(
    origem: str,
    remetente: str,
    projeto: str,
    novo_projeto: bool,
    modelo: str,
    prompt_voz: str,
    callback_url: str = "",
) -> dict:
    # Em modo NUVEM (ou se o Antigravity local não estiver conectado), salva na Fila 24/7!
    if _is_cloud_mode():
        job_id = criar_job(
            origem=origem,
            remetente=remetente,
            projeto=projeto,
            novo_projeto=novo_projeto,
            modelo=modelo,
            prompt_voz=prompt_voz,
            conversation_id="",
            engine_usado="CLOUD_QUEUE",
            status="NA_FILA",
            run_state="RUN_STATE_QUEUED",
            callback_url=callback_url,
        )
        wk = obter_estado_worker()
        return {
            "ok": True,
            "enfileirado": True,
            "notebook_online": wk["online"],
            "job": obter_job(job_id),
        }

    # Modo Local direto
    res = disparar_no_antigravity(
        projeto=projeto,
        novo_projeto=novo_projeto,
        prompt_voz=prompt_voz,
        modelo=modelo,
        origem=origem,
    )
    if not res.get("ok"):
        # Fallback seguro: salva na fila mesmo no local se o LS estiver offline!
        job_id = criar_job(
            origem=origem,
            remetente=remetente,
            projeto=projeto,
            novo_projeto=novo_projeto,
            modelo=modelo,
            prompt_voz=prompt_voz,
            engine_usado="CLOUD_QUEUE",
            status="NA_FILA",
            run_state="RUN_STATE_QUEUED",
            callback_url=callback_url,
        )
        return {"ok": True, "enfileirado": True, "notebook_online": False, "job": obter_job(job_id)}

    job_id = criar_job(
        origem=origem,
        remetente=remetente,
        projeto=projeto,
        novo_projeto=novo_projeto,
        modelo=modelo,
        prompt_voz=prompt_voz,
        conversation_id=res["conversation_id"],
        engine_usado=res["engine"],
        status="EXECUTANDO",
        run_state=res["run_state"],
        callback_url=callback_url,
    )
    iniciar_monitor_callback_n8n(job_id)
    return {"ok": True, "enfileirado": False, "notebook_online": True, "job": obter_job(job_id)}


@bp.route("/manifest.json")
def manifest():
    return send_from_directory(os.path.join(current_app.root_path, "static"), "manifest.json")


@bp.route("/service-worker.js")
def service_worker():
    resp = send_from_directory(os.path.join(current_app.root_path, "static"), "service-worker.js")
    resp.headers["Service-Worker-Allowed"] = "/"
    return resp


@bp.route("/login", methods=["GET", "POST"])
def login():
    erro = ""
    if request.method == "POST":
        pin = (request.form.get("pin") or "").strip()
        if pin == _get_pin():
            session["voice_auth"] = True
            return redirect(url_for("voice.studio"))
        erro = "PIN incorreto. Tente novamente."
    return render_template("login.html", erro=erro)


@bp.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("voice.login"))


@bp.route("/")
@pin_required
def studio():
    status, projetos, _convs = _status_unificado()
    jobs = listar_jobs(25)
    qtd_fila = sum(1 for j in jobs if j["status"] == "NA_FILA")
    webhook_url = f"{request.host_url.rstrip('/')}/api/webhook/whatsapp"
    return render_template(
        "studio.html",
        status=status,
        projetos=projetos,
        jobs=jobs,
        qtd_fila=qtd_fila,
        tem_gemini_live=tem_gemini_live_ativo(),
        webhook_url=webhook_url,
        webhook_token=_get_webhook_token(),
    )


@bp.route("/api/status", methods=["GET"])
@pin_required
def api_status():
    st, projetos, conversas = _status_unificado()
    jobs = listar_jobs(25)
    return jsonify({
        "ok": True,
        "motor": st,
        "projetos": projetos,
        "jobs": jobs,
        "qtd_fila": sum(1 for j in jobs if j["status"] == "NA_FILA"),
        "conversas": conversas,
    })


@bp.route("/api/dispatch", methods=["POST"])
@pin_required
def api_dispatch():
    data = request.get_json(silent=True) or {}
    prompt_voz = (data.get("prompt_voz") or "").strip()
    if len(prompt_voz) < 4:
        return jsonify({"ok": False, "erro": "Fale ou digite um comando com pelo menos 4 caracteres."}), 400

    novo_projeto = bool(data.get("novo_projeto"))
    projeto_raw = (data.get("projeto") or "").strip()
    if novo_projeto:
        projeto = sanitizar_nome_projeto((data.get("novo_projeto_nome") or projeto_raw).upper())
    else:
        projeto = sanitizar_nome_projeto(projeto_raw or "PROJETO_WAGNER")

    modelo = (data.get("modelo") or "pro").strip()
    res = _enfileirar_ou_executar(
        origem="PWA_CELULAR",
        remetente="Celular (Voice Studio)",
        projeto=projeto,
        novo_projeto=novo_projeto,
        modelo=modelo,
        prompt_voz=prompt_voz,
    )
    return jsonify(res)


@bp.route("/api/jobs/<int:job_id>", methods=["GET"])
@pin_required
def api_job_detail(job_id: int):
    if _is_cloud_mode():
        job = obter_job(job_id)
    else:
        job = sincronizar_job_com_antigravity(job_id)
    if not job:
        return jsonify({"ok": False, "erro": "Comando não encontrado."}), 404
    return jsonify({"ok": True, "job": job})


# ==============================================================================
# WEBHOOK WHATSAPP / TELEGRAM (N8N) — FUNCIONA 24/7 MESMO COM NOTEBOOK DESLIGADO
# ==============================================================================
@bp.route("/api/webhook/whatsapp", methods=["POST"])
@bp.route("/api/webhook/n8n", methods=["POST"])
def api_webhook_whatsapp():
    data = request.get_json(silent=True) or {}
    if not _token_valido(request, data):
        return jsonify({"ok": False, "erro": "Token inválido (informe X-Voice-Token)."}), 401

    texto = (
        data.get("texto")
        or data.get("prompt")
        or data.get("transcript")
        or data.get("message")
        or ""
    ).strip()
    if len(texto) < 4:
        return jsonify({"ok": False, "erro": "Campo 'texto' (transcrição do áudio) é obrigatório."}), 400

    remetente = str(data.get("remetente") or data.get("phone") or data.get("chat_id") or "WhatsApp").strip()
    origem = str(data.get("origem") or "WHATSAPP_N8N").strip().upper()
    modelo = str(data.get("modelo") or "pro").strip()
    callback_url = str(data.get("callback_url") or "").strip()

    _, projetos, _ = _status_unificado()
    if data.get("projeto"):
        projeto = sanitizar_nome_projeto(str(data.get("projeto")))
        novo_projeto = bool(data.get("novo_projeto", False))
    else:
        projeto, novo_projeto = _detectar_projeto_no_texto(texto, projetos)

    res = _enfileirar_ou_executar(
        origem=origem,
        remetente=remetente,
        projeto=projeto,
        novo_projeto=novo_projeto,
        modelo=modelo,
        prompt_voz=texto,
        callback_url=callback_url,
    )
    job = res["job"]
    msg = (
        f"🎤 Comando recebido e salvo na *Fila da Nuvem* (Job #{job['id']} · *{projeto}*). Assim que seu notebook conectar com `\\voz`, o Antigravity executa automaticamente!"
        if not res["notebook_online"]
        else f"🎤 Comando recebido! O Antigravity do seu notebook já está trabalhando no projeto *{projeto}* (Job #{job['id']})."
    )
    return jsonify({
        "ok": True,
        "job_id": job["id"],
        "status": job["status"],
        "projeto": projeto,
        "novo_projeto": novo_projeto,
        "mensagem_whatsapp": msg,
    }), 202


# ==============================================================================
# API DO WORKER DO NOTEBOOK (Ponte Segura Nuvem <-> Antigravity no Notebook)
# ==============================================================================
@bp.route("/api/worker/heartbeat", methods=["POST"])
def api_worker_heartbeat():
    data = request.get_json(silent=True) or {}
    if not _token_valido(request, data):
        return jsonify({"ok": False, "erro": "Token inválido."}), 401

    salvar_heartbeat_worker(
        hostname=str(data.get("hostname") or "Notebook")[:80],
        motor_ativo=str(data.get("motor_ativo") or "Antigravity Native")[:120],
        ls_online=bool(data.get("ls_online", True)),
        projetos=data.get("projetos") or [],
        conversas=data.get("conversas") or [],
    )
    jobs_fila = sum(1 for j in listar_jobs(50) if j["status"] == "NA_FILA")
    return jsonify({"ok": True, "jobs_na_fila": jobs_fila})


@bp.route("/api/worker/next", methods=["POST"])
def api_worker_next():
    data = request.get_json(silent=True) or {}
    if not _token_valido(request, data):
        return jsonify({"ok": False, "erro": "Token inválido."}), 401

    job = pegar_proximo_job_na_fila()
    return jsonify({"ok": True, "job": job})


@bp.route("/api/worker/update/<int:job_id>", methods=["POST"])
def api_worker_update(job_id: int):
    data = request.get_json(silent=True) or {}
    if not _token_valido(request, data):
        return jsonify({"ok": False, "erro": "Token inválido."}), 401

    campos = {}
    for k in ("conversation_id", "engine_usado", "status", "run_state", "resumo_agente", "resposta_final", "callback_enviado"):
        if k in data:
            campos[k] = data[k]
    if "acoes_recentes" in data:
        campos["acoes_recentes"] = data["acoes_recentes"]
    atualizar_job(job_id, **campos)
    return jsonify({"ok": True, "job": obter_job(job_id)})


# ==============================================================================
# MODO CONVERSA NATURAL POR VOZ (ARQUITETO + ÁUDIO NEURAL PT-BR)
# ==============================================================================
@bp.route("/api/tts", methods=["POST"])
@pin_required
def api_tts():
    data = request.get_json(silent=True) or {}
    texto = (data.get("texto") or "").strip()
    voz = (data.get("voz") or "thalita").strip().lower()
    if not texto:
        return jsonify({"ok": False, "erro": "Texto vazio"}), 400
    audio_bytes, engine = sintetizar_voz_natural(texto, voz=voz)
    if not audio_bytes:
        return Response(status=204, headers={"X-TTS-Engine": engine})
    return Response(audio_bytes, mimetype="audio/mpeg", headers={"X-TTS-Engine": engine})


@bp.route("/api/conversa/historico", methods=["GET"])
@pin_required
def api_conversa_historico():
    projeto = sanitizar_nome_projeto(request.args.get("projeto") or "PROJETO_WAGNER")
    return jsonify({"ok": True, "projeto": projeto, "mensagens": listar_mensagens_conversa(projeto)})


@bp.route("/api/conversa/limpar", methods=["POST"])
@pin_required
def api_conversa_limpar():
    data = request.get_json(silent=True) or {}
    projeto = sanitizar_nome_projeto(data.get("projeto") or "PROJETO_WAGNER")
    limpar_conversa_projeto(projeto)
    return jsonify({"ok": True})


@bp.route("/api/conversa/enviar", methods=["POST"])
@pin_required
def api_conversa_enviar():
    data = request.get_json(silent=True) or {}
    fala = (data.get("texto") or "").strip()
    if len(fala) < 2:
        return jsonify({"ok": False, "erro": "Não ouvi nada. Pode falar novamente?"}), 400

    novo_projeto = bool(data.get("novo_projeto"))
    projeto_raw = (data.get("novo_projeto_nome") if novo_projeto else data.get("projeto")) or "PROJETO_WAGNER"
    projeto = sanitizar_nome_projeto(projeto_raw.upper() if novo_projeto else projeto_raw)
    modelo = (data.get("modelo") or "pro").strip()
    estilo = (data.get("estilo") or "brainstorm").strip().lower()

    salvar_mensagem_conversa(projeto, "user", fala)
    historico = listar_mensagens_conversa(projeto)

    res_ia = gerar_resposta_conversa(historico, projeto=projeto, novo_projeto=novo_projeto, estilo=estilo)
    resposta = res_ia["resposta"]
    salvar_mensagem_conversa(projeto, "assistant", resposta)

    job_criado = None
    if res_ia.get("disparar_construcao"):
        briefing = consolidar_briefing_da_conversa(listar_mensagens_conversa(projeto), projeto, novo_projeto)
        disp = _enfileirar_ou_executar(
            origem="CONVERSA_VOZ",
            remetente="Celular (Modo Conversa)",
            projeto=projeto,
            novo_projeto=novo_projeto,
            modelo=modelo,
            prompt_voz=briefing,
        )
        job_criado = disp.get("job")

    return jsonify({
        "ok": True,
        "projeto": projeto,
        "resposta": resposta,
        "engine": res_ia["engine"],
        "disparou_construcao": bool(job_criado),
        "job": job_criado,
        "mensagens": listar_mensagens_conversa(projeto),
    })


@bp.route("/api/conversa/construir", methods=["POST"])
@pin_required
def api_conversa_construir():
    data = request.get_json(silent=True) or {}
    novo_projeto = bool(data.get("novo_projeto"))
    projeto_raw = (data.get("novo_projeto_nome") if novo_projeto else data.get("projeto")) or "PROJETO_WAGNER"
    projeto = sanitizar_nome_projeto(projeto_raw.upper() if novo_projeto else projeto_raw)
    modelo = (data.get("modelo") or "pro").strip()

    historico = listar_mensagens_conversa(projeto)
    if not historico:
        return jsonify({"ok": False, "erro": "Converse primeiro sobre o projeto antes de mandar construir!"}), 400

    briefing = consolidar_briefing_da_conversa(historico, projeto, novo_projeto)
    disp = _enfileirar_ou_executar(
        origem="CONVERSA_VOZ",
        remetente="Celular (Modo Conversa)",
        projeto=projeto,
        novo_projeto=novo_projeto,
        modelo=modelo,
        prompt_voz=briefing,
    )
    msg_ok = f"Combinado, Antonio! Já mandei construir {projeto.replace('_', ' ')} com tudo que alinhamos na nossa conversa!"
    salvar_mensagem_conversa(projeto, "assistant", msg_ok)
    return jsonify({
        "ok": True,
        "resposta": msg_ok,
        "notebook_online": disp.get("notebook_online", False),
        "job": disp.get("job"),
        "mensagens": listar_mensagens_conversa(projeto),
    })


# ==============================================================================
# MODO "DOT" AO VIVO — GEMINI 3.8 LIVE API (ÁUDIO NATIVO REAL-TIME + EPHEMERAL TOKEN)
# ==============================================================================
@bp.route("/api/live/config-key", methods=["POST"])
@pin_required
def api_live_config_key():
    data = request.get_json(silent=True) or {}
    chave = (data.get("gemini_api_key") or "").strip()
    if len(chave) < 15:
        return jsonify({"ok": False, "erro": "Cole uma GEMINI_API_KEY válida do Google AI Studio."}), 400
    salvar_gemini_api_key(chave)
    return jsonify({"ok": True, "tem_gemini_live": True})


@bp.route("/api/live/token", methods=["POST"])
@pin_required
def api_live_token():
    data = request.get_json(silent=True) or {}
    novo_projeto = bool(data.get("novo_projeto"))
    projeto_raw = (data.get("novo_projeto_nome") if novo_projeto else data.get("projeto")) or "PROJETO_WAGNER"
    projeto = sanitizar_nome_projeto(projeto_raw.upper() if novo_projeto else projeto_raw)
    estilo = (data.get("estilo") or "brainstorm").strip().lower()
    voz = (data.get("voz") or "Aoede").strip()

    res = criar_token_efemero_live(
        projeto=projeto,
        novo_projeto=novo_projeto,
        estilo=estilo,
        voz=voz,
    )
    if not res.get("ok"):
        code = 400 if res.get("precisa_chave") else 502
        return jsonify(res), code
    return jsonify(res)
