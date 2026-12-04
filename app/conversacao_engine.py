# -*- coding: utf-8 -*-
"""
Motor Conversacional de Arquitetura por Voz (Multi-Turnos em Português Natural).

Permite ao usuário CONVERSAR naturalmente pelo celular:
- Entende a ideia do projeto
- Faz perguntas curtas, humanas e inteligentes (1 a 2 por turno) sobre regras, telas, usuários e integrações
- Detecta automaticamente quando o usuário diz "pode montar / manda ver / constrói agora"
- Consolida todo o diálogo em um briefing técnico completo para o Antigravity construir o projeto!

Motores suportados automaticamente (sem travar):
1. Gemini API (`GEMINI_API_KEY`, resposta em ~1s, funciona 24/7 mesmo no Render com notebook desligado)
2. Antigravity Native (`ConversationService` com `flash_lite`, sem chave extra, funciona no notebook agora)
3. Arquiteto Conversacional Contextual PT-BR (fallback instantâneo caso esteja no Render sem GEMINI_API_KEY)
"""
import os
import re
import time
import requests

from .antigravity_bridge import (
    consultar_conversa_antigravity,
    ler_ultima_resposta_transcript,
    _ls_headers,
)

GATILHOS_CONSTRUIR = [
    "pode montar", "pode construir", "pode fazer", "manda ver",
    "começa a fazer", "comeca a fazer", "cria o projeto agora",
    "constrói agora", "constroi agora", "tá fechado", "ta fechado",
    "pode começar", "pode comecar", "executa agora", "manda bala",
    "bora montar", "vamos construir", "pode criar agora",
]

SYSTEM_ARQUITETO_VOZ = """Você é o Antigravity, parceiro arquiteto de software do Antonio, conversando por VOZ como uma pessoa real, calorosa, inteligente e objetiva em português do Brasil.

REGRAS IMPORTANTES PARA SOAR 100% HUMANO (NADA ROBOTIZADO):
1. Fale de forma natural, leve e amigável, como um sócio de tecnologia conversando numa ligação. Use frases curtas e diretas (no máximo 3 a 4 frases por resposta).
2. NUNCA use asteriscos, markdown, tópicos com hífen, emojis ou termos técnicos pesados que fiquem estranhos quando lidos em voz alta. Escreva exatamente como se fala.
3. Seu papel nesta conversa é ajudar o Antonio a refinar a ideia do projeto fazendo 1 ou 2 perguntas inteligentes por vez (ex: quem vai usar, qual a tela principal, se precisa de login, WhatsApp, banco de dados ou celular/PWA).
4. Quando já tiver clareza suficiente (depois de 2 ou 3 trocas), resuma rapidinho em 2 frases o que vocês combinaram e pergunte: "Posso mandar montar o projeto assim ou quer acrescentar mais algum detalhe?"
5. Se o Antonio disser algo como "pode montar", "manda ver" ou confirmar a construção, responda com entusiasmo curto confirmando que você já está disparando a construção agora mesmo!"""


def usuario_pediu_para_construir(texto: str) -> bool:
    low = (texto or "").strip().lower()
    return any(g in low for g in GATILHOS_CONSTRUIR)


def _responder_via_gemini_api(historico: list[dict], projeto: str, novo_projeto: bool) -> str | None:
    api_key = (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip()
    if not api_key:
        return None
    modelo = (os.getenv("GEMINI_VOICE_MODEL") or "gemini-2.5-flash").strip()
    contexto = f"Contexto atual: {'Novo projeto chamado ' + projeto if novo_projeto else 'Projeto existente ' + projeto}."

    contents = []
    for msg in historico[-12:]:
        role = "user" if msg["role"] == "user" else "model"
        contents.append({"role": role, "parts": [{"text": msg["texto"]}]})

    try:
        r = requests.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent?key={api_key}",
            json={
                "system_instruction": {"parts": [{"text": SYSTEM_ARQUITETO_VOZ + "\n\n" + contexto}]},
                "contents": contents,
                "generationConfig": {"temperature": 0.7, "maxOutputTokens": 260},
            },
            timeout=15,
        )
        if r.ok:
            cands = r.json().get("candidates") or []
            if cands:
                parts = (cands[0].get("content") or {}).get("parts") or []
                txt = "".join(p.get("text", "") for p in parts).strip()
                if txt:
                    return txt
    except Exception:
        pass
    return None


def _responder_via_antigravity_rapido(historico: list[dict], projeto: str, novo_projeto: bool) -> str | None:
    """
    Usa o próprio Antigravity local (tier flash_lite, somente conversa, sem chamar ferramentas)
    para responder em português natural quando não há GEMINI_API_KEY configurada.
    """
    addr = (os.getenv("ANTIGRAVITY_LS_ADDRESS") or "").strip()
    csrf = (os.getenv("ANTIGRAVITY_CSRF_TOKEN") or "").strip()
    project_id = (os.getenv("ANTIGRAVITY_PROJECT_ID") or "").strip()
    if not addr or not csrf:
        return None

    transcricao = "\n".join(
        f"{'Antonio' if m['role'] == 'user' else 'Você'}: {m['texto']}"
        for m in historico[-8:]
    )
    prompt = (
        f"{SYSTEM_ARQUITETO_VOZ}\n\n"
        f"ATENÇÃO CRÍTICA: Esta é uma resposta RÁPIDA DE CONVERSA POR VOZ. NÃO use nenhuma ferramenta, NÃO leia arquivos e NÃO rode comandos. Apenas responda ao Antonio em 2 a 4 frases naturais faladas em português.\n\n"
        f"Projeto alvo: {projeto} ({'novo projeto' if novo_projeto else 'projeto existente'}).\n"
        f"Histórico da conversa até agora:\n{transcricao}\n\n"
        f"Sua resposta falada agora:"
    )

    payload = {
        "title": f"💬 Voz · {projeto}",
        "model": "flash_lite",
        "tags": ["voice-chat"],
        "prompt": [{"text": prompt}],
    }
    if project_id:
        payload["projectId"] = project_id

    try:
        r = requests.post(
            f"http://{addr}/product.v1.ConversationService/CreateConversation",
            headers=_ls_headers(csrf),
            json=payload,
            timeout=10,
        )
        if not r.ok:
            return None
        conv_id = (r.json().get("conversation") or {}).get("id", "")
        if not conv_id:
            return None

        # Aguarda até 18s a resposta conversacional curta do flash_lite
        inicio = time.time()
        while time.time() - inicio < 18:
            time.sleep(1.2)
            conv = consultar_conversa_antigravity(conv_id)
            if not conv:
                continue
            st = (conv.get("state") or {}).get("runState", "")
            trans = ler_ultima_resposta_transcript(conv_id)
            if st == "RUN_STATE_IDLE" and trans["resposta"]:
                # Arquiva a mini-conversa de chat para não poluir a barra lateral do usuário
                try:
                    requests.post(
                        f"http://{addr}/product.v1.ConversationService/UpdateConversation",
                        headers=_ls_headers(csrf),
                        json={"conversationId": conv_id, "annotations": {"archived": True}},
                        timeout=3,
                    )
                except Exception:
                    pass
                return trans["resposta"]
    except Exception:
        pass
    return None


def _responder_arquiteto_contextual_local(historico: list[dict], projeto: str, novo_projeto: bool) -> str:
    """
    Fallback instantâneo em português natural (funciona até no Render 24/7 sem GEMINI_API_KEY!).
    Analisa o turno da conversa e o assunto falado para fazer perguntas inteligentes e humanas.
    """
    turnos_usuario = [m["texto"] for m in historico if m["role"] == "user"]
    ultima = (turnos_usuario[-1] if turnos_usuario else "").lower()
    tudo = " ".join(turnos_usuario).lower()
    n = len(turnos_usuario)

    if n <= 1:
        if any(k in ultima for k in ("crm", "venda", "vendedor", "cliente", "lead", "funil")):
            return (
                f"Boa ideia, Antonio! Para a gente deixar esse projeto {projeto.replace('_', ' ')} redondo, "
                "me conta duas coisas rápidas: quem vai usar no dia a dia, só você ou uma equipe de vendedores, "
                "e você quer controle de comissões ou metas junto?"
            )
        if any(k in ultima for k in ("dashboard", "relatório", "relatorio", "kpi", "gráfico", "grafico", "bi")):
            return (
                "Adorei a ideia do painel! Antes de montar, me diz rapidinho: "
                "os dados vão vir do seu banco de dados ou de uma planilha, e quais são os três indicadores mais importantes que você quer ver logo no topo?"
            )
        if any(k in ultima for k in ("app", "celular", "agenda", "agendamento", "salão", "barbearia", "clínica", "clinica")):
            return (
                "Muito bom! Esse estilo de aplicativo no celular funciona super bem. "
                "Me fala duas coisas para eu desenhar certinho: o cliente final também vai acessar para fazer pedidos ou agendamentos, "
                "e você quer integração com aviso no WhatsApp?"
            )
        return (
            f"Legal, Antonio! Entendi a direção para {projeto.replace('_', ' ')}. "
            "Me diz duas coisas rápidas para eu estruturar do jeito certo: quem vai usar esse sistema no dia a dia, "
            "e qual é a primeira tela mais importante que você imagina abrindo nele?"
        )

    if n == 2:
        if "whatsapp" not in tudo and "pix" not in tudo:
            return (
                "Perfeito, anotei tudo aqui! E sobre o visual e automações: "
                "você prefere um painel focado em celular estilo aplicativo ou mais executivo para computador? "
                "Quer incluir alguma integração com WhatsApp, Pix ou exportação para Excel?"
            )
        return (
            "Ótimo, isso já deixa o escopo bem claro! "
            "Você quer que eu já coloque dados de demonstração prontos para você testar e mostrar para outras pessoas assim que ficar pronto, "
            "ou prefere começar com o cadastro zerado?"
        )

    return (
        f"Show de bola, Antonio! Já reuni tudo que a gente conversou para {projeto.replace('_', ' ')} com todas as regras e telas que você pediu. "
        "Quer acrescentar mais algum detalhe, ou já posso mandar construir o projeto agora mesmo? "
        "É só falar pode montar ou tocar no botão verde aqui na tela!"
    )


def gerar_resposta_conversa(historico: list[dict], projeto: str, novo_projeto: bool) -> dict:
    """
    Gera a resposta falada natural do arquiteto e informa se o usuário já aprovou a construção.
    """
    ultima_fala = historico[-1]["texto"] if historico else ""
    quer_construir = usuario_pediu_para_construir(ultima_fala) and len(historico) >= 2

    if quer_construir:
        return {
            "resposta": f"Fechado, Antonio! Já peguei tudo o que combinamos na nossa conversa e estou disparando a construção de {projeto.replace('_', ' ')} agora mesmo. Você já pode acompanhar o progresso aqui na tela!",
            "engine": "trigger_build",
            "disparar_construcao": True,
        }

    # 1) Gemini API (mais rápido, 24/7 na nuvem)
    txt = _responder_via_gemini_api(historico, projeto, novo_projeto)
    if txt:
        return {"resposta": txt, "engine": "gemini_api", "disparar_construcao": False}

    # 2) Antigravity Native (funciona no notebook sem precisar de API key)
    txt = _responder_via_antigravity_rapido(historico, projeto, novo_projeto)
    if txt:
        return {"resposta": txt, "engine": "antigravity_flash", "disparar_construcao": False}

    # 3) Fallback contextual instantâneo em PT-BR
    txt = _responder_arquiteto_contextual_local(historico, projeto, novo_projeto)
    return {"resposta": txt, "engine": "arquiteto_local", "disparar_construcao": False}


def consolidar_briefing_da_conversa(historico: list[dict], projeto: str, novo_projeto: bool) -> str:
    linhas = []
    for m in historico:
        quem = "USUÁRIO (Antonio)" if m["role"] == "user" else "ARQUITETO"
        linhas.append(f"- {quem}: {m['texto']}")
    dialogo = "\n".join(linhas)
    return (
        f"CONSTRUA O PROJETO COMPLETO COM BASE NA CONVERSA DE ARQUITETURA POR VOZ ABAIXO:\n\n"
        f"Projeto alvo: {projeto} ({'CRIAR NOVO PROJETO' if novo_projeto else 'ATUALIZAR PROJETO EXISTENTE'})\n\n"
        f"Histórico completo do alinhamento por voz:\n{dialogo}\n\n"
        f"Entregue a aplicação completa, moderna, responsiva, testada e funcionando sem erros."
    )
