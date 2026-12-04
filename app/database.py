# -*- coding: utf-8 -*-
import json
import os
import sqlite3
from datetime import datetime, timedelta

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.getenv("VOICE_DB_PATH") or os.path.join(BASE_DIR, "voice_studio.db")


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS voice_jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            origem TEXT NOT NULL DEFAULT 'PWA',
            remetente TEXT DEFAULT '',
            projeto TEXT NOT NULL,
            novo_projeto INTEGER NOT NULL DEFAULT 0,
            modelo TEXT NOT NULL DEFAULT 'pro',
            prompt_voz TEXT NOT NULL,
            conversation_id TEXT DEFAULT '',
            engine_usado TEXT DEFAULT 'ANTIGRAVITY_LS',
            status TEXT NOT NULL DEFAULT 'NA_FILA',
            run_state TEXT DEFAULT 'RUN_STATE_QUEUED',
            acoes_json TEXT DEFAULT '[]',
            resumo_agente TEXT DEFAULT '',
            resposta_final TEXT DEFAULT '',
            callback_url TEXT DEFAULT '',
            callback_enviado INTEGER NOT NULL DEFAULT 0,
            criado_em TEXT NOT NULL,
            atualizado_em TEXT NOT NULL
        )
        """
    )
    # Migração segura caso a tabela já exista sem `acoes_json`
    cols = {r[1] for r in cur.execute("PRAGMA table_info(voice_jobs)").fetchall()}
    if "acoes_json" not in cols:
        cur.execute("ALTER TABLE voice_jobs ADD COLUMN acoes_json TEXT DEFAULT '[]'")

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS worker_state (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            hostname TEXT DEFAULT '',
            motor_ativo TEXT DEFAULT '',
            ls_online INTEGER NOT NULL DEFAULT 0,
            projetos_json TEXT DEFAULT '[]',
            conversas_json TEXT DEFAULT '[]',
            ultimo_heartbeat TEXT DEFAULT ''
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS voice_dialogs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            projeto TEXT NOT NULL,
            role TEXT NOT NULL,
            texto TEXT NOT NULL,
            criado_em TEXT NOT NULL
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS app_settings (
            chave TEXT PRIMARY KEY,
            valor TEXT NOT NULL,
            atualizado_em TEXT NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()


def criar_job(
    origem: str,
    remetente: str,
    projeto: str,
    novo_projeto: bool,
    modelo: str,
    prompt_voz: str,
    conversation_id: str = "",
    engine_usado: str = "CLOUD_QUEUE",
    status: str = "NA_FILA",
    run_state: str = "RUN_STATE_QUEUED",
    callback_url: str = "",
) -> int:
    agora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO voice_jobs (
            origem, remetente, projeto, novo_projeto, modelo, prompt_voz,
            conversation_id, engine_usado, status, run_state, acoes_json,
            callback_url, criado_em, atualizado_em
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '[]', ?, ?, ?)
        """,
        (
            origem, remetente, projeto, 1 if novo_projeto else 0, modelo, prompt_voz,
            conversation_id, engine_usado, status, run_state, callback_url,
            agora, agora,
        ),
    )
    job_id = cur.lastrowid
    conn.commit()
    conn.close()
    return job_id


def atualizar_job(job_id: int, **campos):
    if not campos:
        return
    if "acoes_recentes" in campos:
        campos["acoes_json"] = json.dumps(campos.pop("acoes_recentes") or [], ensure_ascii=False)
    campos["atualizado_em"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    sets = ", ".join(f"{k} = ?" for k in campos.keys())
    vals = list(campos.values()) + [job_id]
    conn = get_conn()
    conn.execute(f"UPDATE voice_jobs SET {sets} WHERE id = ?", vals)
    conn.commit()
    conn.close()


def _hydrate_job(row) -> dict | None:
    if not row:
        return None
    d = dict(row)
    try:
        d["acoes_recentes"] = json.loads(d.get("acoes_json") or "[]")
    except Exception:
        d["acoes_recentes"] = []
    return d


def obter_job(job_id: int) -> dict | None:
    conn = get_conn()
    row = conn.execute("SELECT * FROM voice_jobs WHERE id = ?", (job_id,)).fetchone()
    conn.close()
    return _hydrate_job(row)


def listar_jobs(limite: int = 25) -> list[dict]:
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM voice_jobs ORDER BY id DESC LIMIT ?", (limite,)
    ).fetchall()
    conn.close()
    return [_hydrate_job(r) for r in rows]


def pegar_proximo_job_na_fila() -> dict | None:
    """Puxa atomicamente o próximo job `NA_FILA` (FIFO) e marca como `EXECUTANDO`."""
    conn = get_conn()
    try:
        cur = conn.cursor()
        row = cur.execute(
            "SELECT * FROM voice_jobs WHERE status = 'NA_FILA' ORDER BY id ASC LIMIT 1"
        ).fetchone()
        if not row:
            return None
        agora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cur.execute(
            "UPDATE voice_jobs SET status = 'EXECUTANDO', run_state = 'RUN_STATE_RUNNING', atualizado_em = ? WHERE id = ? AND status = 'NA_FILA'",
            (agora, row["id"]),
        )
        conn.commit()
        if cur.rowcount == 0:
            return None
        updated = cur.execute("SELECT * FROM voice_jobs WHERE id = ?", (row["id"],)).fetchone()
        return _hydrate_job(updated)
    finally:
        conn.close()


def salvar_heartbeat_worker(hostname: str, motor_ativo: str, ls_online: bool, projetos: list, conversas: list):
    agora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn = get_conn()
    conn.execute(
        """
        INSERT INTO worker_state (id, hostname, motor_ativo, ls_online, projetos_json, conversas_json, ultimo_heartbeat)
        VALUES (1, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            hostname = excluded.hostname,
            motor_ativo = excluded.motor_ativo,
            ls_online = excluded.ls_online,
            projetos_json = excluded.projetos_json,
            conversas_json = excluded.conversas_json,
            ultimo_heartbeat = excluded.ultimo_heartbeat
        """,
        (
            hostname,
            motor_ativo,
            1 if ls_online else 0,
            json.dumps(projetos or [], ensure_ascii=False),
            json.dumps(conversas or [], ensure_ascii=False),
            agora,
        ),
    )
    conn.commit()
    conn.close()


def obter_estado_worker() -> dict:
    conn = get_conn()
    row = conn.execute("SELECT * FROM worker_state WHERE id = 1").fetchone()
    conn.close()
    if not row:
        return {
            "online": False,
            "hostname": "",
            "motor_ativo": "Aguardando Notebook conectar",
            "projetos": [],
            "conversas": [],
            "ultimo_heartbeat": "",
        }
    hb_str = row["ultimo_heartbeat"] or ""
    online = False
    if hb_str:
        try:
            dt = datetime.strptime(hb_str, "%Y-%m-%d %H:%M:%S")
            online = (datetime.now() - dt) <= timedelta(seconds=25) and bool(row["ls_online"])
        except Exception:
            online = False
    try:
        projetos = json.loads(row["projetos_json"] or "[]")
    except Exception:
        projetos = []
    try:
        conversas = json.loads(row["conversas_json"] or "[]")
    except Exception:
        conversas = []
    return {
        "online": online,
        "hostname": row["hostname"] or "",
        "motor_ativo": row["motor_ativo"] or "",
        "projetos": projetos,
        "conversas": conversas,
        "ultimo_heartbeat": hb_str,
    }


def salvar_mensagem_conversa(projeto: str, role: str, texto: str):
    agora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn = get_conn()
    conn.execute(
        "INSERT INTO voice_dialogs (projeto, role, texto, criado_em) VALUES (?, ?, ?, ?)",
        (projeto, role, texto, agora),
    )
    conn.commit()
    conn.close()


def listar_mensagens_conversa(projeto: str, limite: int = 30) -> list[dict]:
    conn = get_conn()
    rows = conn.execute(
        "SELECT id, projeto, role, texto, criado_em FROM voice_dialogs WHERE projeto = ? ORDER BY id DESC LIMIT ?",
        (projeto, limite),
    ).fetchall()
    conn.close()
    return [dict(r) for r in reversed(rows)]


def limpar_conversa_projeto(projeto: str):
    conn = get_conn()
    conn.execute("DELETE FROM voice_dialogs WHERE projeto = ?", (projeto,))
    conn.commit()
    conn.close()


def salvar_config(chave: str, valor: str):
    agora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn = get_conn()
    conn.execute(
        """
        INSERT INTO app_settings (chave, valor, atualizado_em) VALUES (?, ?, ?)
        ON CONFLICT(chave) DO UPDATE SET valor = excluded.valor, atualizado_em = excluded.atualizado_em
        """,
        (chave, valor, agora),
    )
    conn.commit()
    conn.close()


def obter_config(chave: str) -> str:
    conn = get_conn()
    row = conn.execute("SELECT valor FROM app_settings WHERE chave = ?", (chave,)).fetchone()
    conn.close()
    return (row["valor"] if row else "") or ""
