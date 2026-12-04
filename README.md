# 🎤 Antigravity Voice Studio (Mobile PWA + WhatsApp/n8n)

Fale pelo seu celular (App PWA ou áudio no WhatsApp/Telegram via n8n) e acione o **Google Antigravity** na sua máquina para criar, editar, testar e publicar projetos automaticamente.

## Arquitetura Híbrida
1. **App Mobile PWA (`/`):**
   - Protegido por **PIN** (`VOICE_STUDIO_PIN`, padrão `2026`).
   - Botão gigante de microfone (`Web Speech API` em `pt-BR`) com transcrição ao vivo + modo envio automático.
   - Seletor de **Projeto Existente** (lê automaticamente as pastas de `PROJETOS\`) ou **+ Novo Projeto**.
   - Acompanhamento em tempo real do status da execução no Antigravity + histórico completo.
2. **Webhook WhatsApp / Telegram via n8n (`POST /api/webhook/whatsapp`):**
   - Protegido pelo header `X-Voice-Token`.
   - Detecta automaticamente qual projeto você citou na fala (ou cria um novo).
   - Quando o Antigravity conclui a tarefa, dispara automaticamente o `callback_url` para o n8n responder no seu WhatsApp/Telegram.
   - Workflow pronto para importar: `n8n/workflow_whatsapp_antigravity.json`.

## Como Rodar
Inicie a partir do terminal do **Google Antigravity** (para herdar automaticamente a ponte nativa `ConversationService`):

```bash
pip install -r requirements.txt
python run.py
```

Acesse: `http://localhost:5950` (PIN padrão: `2026` — personalize criando um arquivo `.env` baseado em `.env.example`).
