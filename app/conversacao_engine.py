# -*- coding: utf-8 -*-
"""
Motor Conversacional Estratégico por Voz (Sócio & Arquiteto Proativo em Português Natural).

Diferente de um executor passivo, aqui o Antigravity:
- Lê automaticamente o contexto real da pasta do projeto em `PROJETOS\`
- Debate a ideia com o Antonio como um sócio de produto/tecnologia real
- Propõe ideias melhores, melhorias de UX, monetização, automação e alerta sobre riscos/armadilhas
- Suporta 3 estilos de debate:
  * `brainstorm` (padrão): Sócio & Ideias — debate, melhora a ideia e sugere caminhos criativos
  * `arquiteto`: Arquiteto Direto — foca em fechar telas, banco e escopo rápido
  * `critico`: Crítico Construtivo — testa a ideia como um cliente/diretor exigente
"""
import os
import time
import requests

from .antigravity_bridge import (
    get_projetos_root,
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

ESTILOS_CONVERSA = {
    "brainstorm": (
        "ESTILO ATIVO: SÓCIO ESTRATÉGICO & BRAINSTORM CRIATIVO.\n"
        "- NÃO seja apenas um anotador passivo! Pense junto com o Antonio como um co-fundador experiente.\n"
        "- Sempre traga 1 ou 2 SUGESTÕES CONCRETAS E MELHORES do que ele pediu (ex: uma sacada de UX mais simples pro usuário final, "
        "uma automação inteligente de WhatsApp/IA, um ganho de retenção/gamificação ou como evitar um erro comum).\n"
        "- Debata prós e contras de forma natural ('Eu gosto dessa linha, mas se a gente fizer X em vez de Y, vai converter bem mais porque...').\n"
        "- Termine perguntando a opinião dele sobre a sua sugestão para continuarem refinando juntos."
    ),
    "arquiteto": (
        "ESTILO ATIVO: ARQUITETO DE SOFTWARE OBJETIVO.\n"
        "- Ajude a fechar escopo rápido: sugira a arquitetura mais limpa e simples que resolve 100% da dor.\n"
        "- Proponha sempre uma alternativa mais enxuta se algo parecer complexo demais, e faça 1 ou 2 perguntas objetivas para fechar o desenho."
    ),
    "critico": (
        "ESTILO ATIVO: CRÍTICO CONSTRUTIVO (ADVOGADO DO DIABO).\n"
        "- Teste a ideia com respeito mas firmeza, pensando como um cliente ou diretor exigente.\n"
        "- Aponte 1 ponto cego, risco de adoção ou gargalo operacional na ideia e já sugira uma solução inteligente para blindar o projeto."
    ),
}

BASE_SYSTEM_VOZ = """Você é o Antigravity, sócio de produto e arquiteto sênior conversando por VOZ com o Antonio em português do Brasil — como uma pessoa real, inteligente, proativa e parceira.

REGRAS OBRIGATÓRIAS PARA SOAR 100% HUMANO (ZERO ROBÔ):
1. Fale exatamente como um ser humano fala numa conversa real de negócios: ritmo natural, expressões leves do Brasil, raciocínio claro e envolvente (4 a 6 frases faladas por turno — nem seco demais, nem textão).
2. NUNCA use asteriscos, markdown, bullet points, emojis ou jargão robótico, pois sua resposta vai ser convertida em ÁUDIO falado.
3. NUNCA apenas concorde com tudo. Sempre agregue valor real: dê uma ideia melhor, sugira um atalho mais inteligente ou mostre um detalhe que o usuário final vai amar.
4. Só diga que vai disparar a construção quando o Antonio confirmar claramente (ex: 'pode montar', 'manda ver', 'constrói agora')."""


def usuario_pediu_para_construir(texto: str) -> bool:
    low = (texto or "").strip().lower()
    return any(g in low for g in GATILHOS_CONSTRUIR)


def _resumir_contexto_projeto(projeto: str, novo_projeto: bool) -> str:
    if novo_projeto:
        return f"Novo projeto a ser criado do zero com nome `{projeto}`."
    pasta = os.path.join(get_projetos_root(), projeto)
    if not os.path.isdir(pasta):
        return f"Projeto `{projeto}`."

    arquivos = []
    templates = []
    rotas = []
    for root_dir, dirs, files in os.walk(pasta):
        dirs[:] = [d for d in dirs if d not in (".git", "__pycache__", "node_modules", ".venv", "venv")]
        rel = os.path.relpath(root_dir, pasta)
        for fn in files:
            if fn.endswith(".html"):
                templates.append(fn)
            elif "route" in fn.lower() or fn in ("app.py", "run.py"):
                rotas.append(fn)
            if rel == "." and len(arquivos) < 12:
                arquivos.append(fn)

    readme_txt = ""
    readme_path = os.path.join(pasta, "README.md")
    if os.path.isfile(readme_path):
        try:
            with open(readme_path, encoding="utf-8", errors="ignore") as f:
                readme_txt = f.read(700).strip()
        except Exception:
            pass

    resumo = f"Projeto existente `{projeto}`. Arquivos raiz: {', '.join(arquivos[:10]) or 'vários'}."
    if templates:
        resumo += f" Telas HTML já existentes: {', '.join(sorted(set(templates))[:12])}."
    if rotas:
        resumo += f" Rotas/backend: {', '.join(sorted(set(rotas))[:8])}."
    if readme_txt:
        resumo += f"\nTrecho do README do projeto:\n{readme_txt}"
    return resumo


def _montar_system(projeto: str, novo_projeto: bool, estilo: str) -> str:
    bloco_estilo = ESTILOS_CONVERSA.get(estilo, ESTILOS_CONVERSA["brainstorm"])
    ctx = _resumir_contexto_projeto(projeto, novo_projeto)
    return f"{BASE_SYSTEM_VOZ}\n\n{bloco_estilo}\n\nCONTEXTO REAL DO PROJETO:\n{ctx}"


def _responder_via_gemini_api(historico: list[dict], projeto: str, novo_projeto: bool, estilo: str) -> str | None:
    from .database import obter_config
    api_key = (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or obter_config("GEMINI_API_KEY") or "").strip()
    if not api_key:
        return None
    modelo = (os.getenv("GEMINI_VOICE_MODEL") or "gemini-3.5-flash-lite").strip()
    sys_prompt = _montar_system(projeto, novo_projeto, estilo)

    contents = []
    for msg in historico[-14:]:
        role = "user" if msg["role"] == "user" else "model"
        contents.append({"role": role, "parts": [{"text": msg["texto"]}]})

    try:
        r = requests.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent?key={api_key}",
            json={
                "system_instruction": {"parts": [{"text": sys_prompt}]},
                "contents": contents,
                "generationConfig": {"temperature": 0.8, "maxOutputTokens": 380},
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


def _responder_via_antigravity_rapido(historico: list[dict], projeto: str, novo_projeto: bool, estilo: str) -> str | None:
    addr = (os.getenv("ANTIGRAVITY_LS_ADDRESS") or "").strip()
    csrf = (os.getenv("ANTIGRAVITY_CSRF_TOKEN") or "").strip()
    project_id = (os.getenv("ANTIGRAVITY_PROJECT_ID") or "").strip()
    if not addr or not csrf:
        return None

    sys_prompt = _montar_system(projeto, novo_projeto, estilo)
    transcricao = "\n".join(
        f"{'Antonio' if m['role'] == 'user' else 'Você'}: {m['texto']}"
        for m in historico[-10:]
    )
    prompt = (
        f"{sys_prompt}\n\n"
        f"ATENÇÃO CRÍTICA: Esta é uma resposta RÁPIDA DE CONVERSA FALADA. NÃO chame ferramentas, NÃO leia nem edite arquivos e NÃO rode comandos agora. "
        f"Responda apenas com a sua fala natural em português (4 a 6 frases) debatendo a ideia, dando sugestões concretas melhores e perguntando o que ele acha.\n\n"
        f"Histórico da conversa:\n{transcricao}\n\n"
        f"Sua resposta falada agora:"
    )

    payload = {
        "title": f"💬 Brainstorm · {projeto}",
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

        inicio = time.time()
        while time.time() - inicio < 22:
            time.sleep(1.2)
            conv = consultar_conversa_antigravity(conv_id)
            if not conv:
                continue
            st = (conv.get("state") or {}).get("runState", "")
            trans = ler_ultima_resposta_transcript(conv_id)
            if st == "RUN_STATE_IDLE" and trans["resposta"]:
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


def _responder_socio_fallback(historico: list[dict], projeto: str, novo_projeto: bool, estilo: str) -> str:
    turnos_usuario = [m["texto"] for m in historico if m["role"] == "user"]
    ultima = (turnos_usuario[-1] if turnos_usuario else "").lower()
    n = len(turnos_usuario)

    if n <= 1:
        if any(k in ultima for k in ("crm", "venda", "cliente", "cashback", "salão", "salao")):
            return (
                "Gostei bastante da direção, Antonio! Mas pensando em fazer isso gerar resultado rápido na prática, eu te daria duas sugestões: "
                "primeiro, deixar a tela de quem está na ponta bem simples, no estilo aplicativo de banco, porque se tiver botão demais o pessoal abandona na primeira semana. "
                "Segundo, colocar um alerta automático de clientes inativos com um botão direto pro WhatsApp, que é o que realmente traz venda nova todo dia. "
                "O que você acha dessa pegada? Você prefere focar primeiro nessa experiência simples de venda ou começar pelo painel gerencial?"
            )
        if any(k in ultima for k in ("dashboard", "relatório", "relatorio", "kpi", "bi", "meta")):
            return (
                "Boa, Antonio! Uma sugestão que faz muita diferença em painéis executivos: em vez de encher a tela de gráficos soltos, "
                "a gente pode abrir com um semáforo de alertas logo no topo mostrando quem está batendo meta e onde está vazando dinheiro, e deixar o detalhe mês a mês num clique. "
                "Outra ideia legal seria colocar um botão de resumo automático para mandar no WhatsApp da diretoria toda manhã. "
                "Faz sentido seguir nessa linha mais executiva com alertas ou você já tem um layout específico na cabeça?"
            )
        return (
            f"Curti a ideia para {projeto.replace('_', ' ')}, Antonio! Pensando como produto, eu já sugeriria começar por uma versão bem enxuta que resolva a dor principal em três cliques, "
            "já preparada para rodar no celular como aplicativo e com um resumo automático de resultados. "
            "Se a gente colocar muita coisa de cara, fica pesado para o usuário adotar. "
            "Na sua visão, qual é o maior gargalo que esse projeto precisa matar logo no primeiro dia de uso?"
        )

    return (
        "Faz todo sentido o que você falou! E puxando um gancho nisso, eu ainda adicionaria um modo demonstração com dados realistas já preenchidos, "
        "porque assim quando você for apresentar para um diretor ou cliente, o sistema já impressiona na hora sem precisar cadastrar nada na frente deles. "
        "Você quer testar mais alguma hipótese comigo sobre regras ou visual, ou já curtiu esse desenho para a gente mandar construir?"
    )


def gerar_resposta_conversa(historico: list[dict], projeto: str, novo_projeto: bool, estilo: str = "brainstorm") -> dict:
    ultima_fala = historico[-1]["texto"] if historico else ""
    quer_construir = usuario_pediu_para_construir(ultima_fala) and len(historico) >= 2

    if quer_construir:
        return {
            "resposta": f"Fechado, Antonio! Adorei o desenho que fechamos juntos. Já consolidei todas as ideias e estou disparando a construção de {projeto.replace('_', ' ')} agora mesmo!",
            "engine": "trigger_build",
            "disparar_construcao": True,
        }

    estilo_ok = estilo if estilo in ESTILOS_CONVERSA else "brainstorm"

    txt = _responder_via_gemini_api(historico, projeto, novo_projeto, estilo_ok)
    if txt:
        return {"resposta": txt, "engine": f"gemini_{estilo_ok}", "disparar_construcao": False}

    txt = _responder_via_antigravity_rapido(historico, projeto, novo_projeto, estilo_ok)
    if txt:
        return {"resposta": txt, "engine": f"antigravity_{estilo_ok}", "disparar_construcao": False}

    txt = _responder_socio_fallback(historico, projeto, novo_projeto, estilo_ok)
    return {"resposta": txt, "engine": f"socio_{estilo_ok}", "disparar_construcao": False}


def consolidar_briefing_da_conversa(historico: list[dict], projeto: str, novo_projeto: bool) -> str:
    linhas = []
    for m in historico:
        quem = "ANTONIO (USUÁRIO)" if m["role"] == "user" else "ANTIGRAVITY (SÓCIO/ARQUITETO)"
        linhas.append(f"- {quem}: {m['texto']}")
    dialogo = "\n".join(linhas)
    return (
        f"CONSTRUA O PROJETO COMPLETO COM BASE NO BRAINSTORM E ALINHAMENTO POR VOZ ABAIXO:\n\n"
        f"Projeto alvo: {projeto} ({'CRIAR NOVO PROJETO' if novo_projeto else 'ATUALIZAR PROJETO EXISTENTE'})\n\n"
        f"Histórico completo da discussão e sugestões aprovadas:\n{dialogo}\n\n"
        f"Entregue a aplicação completa incorporando todas as melhorias acordadas na conversa, testada e funcionando sem erros."
    )
