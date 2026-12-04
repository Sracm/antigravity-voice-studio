// ==============================================================================
// ANTIGRAVITY VOICE STUDIO — MODO "DOT" AO VIVO (GEMINI 3.8 LIVE API)
// Áudio nativo bidirecional em tempo real (16kHz PCM -> WebSocket -> 24kHz PCM)
// com interrupção instantânea (barge-in) e disparo assíncrono no Antigravity!
// ==============================================================================

const DotLive = (() => {
  let ws = null;
  let micStream = null;
  let inputCtx = null;
  let processor = null;
  let outputCtx = null;
  let nextPlayTime = 0;
  let activeSources = [];
  let connected = false;
  let setupReady = false;
  let callbacks = {};
  let userBuf = '';
  let modelBuf = '';

  function downsampleTo16k(float32, inputRate) {
    if (inputRate === 16000) return float32;
    const ratio = inputRate / 16000;
    const newLen = Math.round(float32.length / ratio);
    const out = new Float32Array(newLen);
    let offsetOut = 0;
    let offsetIn = 0;
    while (offsetOut < newLen) {
      const nextIn = Math.round((offsetOut + 1) * ratio);
      let sum = 0;
      let count = 0;
      for (let i = offsetIn; i < nextIn && i < float32.length; i++) {
        sum += float32[i];
        count++;
      }
      out[offsetOut] = count > 0 ? sum / count : 0;
      offsetOut++;
      offsetIn = nextIn;
    }
    return out;
  }

  function floatToInt16Bytes(float32) {
    const buf = new ArrayBuffer(float32.length * 2);
    const view = new DataView(buf);
    for (let i = 0; i < float32.length; i++) {
      const s = Math.max(-1, Math.min(1, float32[i]));
      view.setInt16(i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true);
    }
    return new Uint8Array(buf);
  }

  function bytesToBase64(bytes) {
    let bin = '';
    const chunk = 0x8000;
    for (let i = 0; i < bytes.length; i += chunk) {
      bin += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
    }
    return btoa(bin);
  }

  function base64ToInt16(b64) {
    const bin = atob(b64);
    const len = bin.length;
    const bytes = new Uint8Array(len);
    for (let i = 0; i < len; i++) bytes[i] = bin.charCodeAt(i);
    return new Int16Array(bytes.buffer);
  }

  function clearAudioQueue() {
    activeSources.forEach((src) => {
      try { src.stop(); } catch (e) {}
    });
    activeSources = [];
    if (outputCtx) nextPlayTime = outputCtx.currentTime;
  }

  function schedulePcm24k(b64Audio) {
    if (!outputCtx) return;
    if (outputCtx.state === 'suspended') outputCtx.resume().catch(() => {});
    const pcm16 = base64ToInt16(b64Audio);
    const float32 = new Float32Array(pcm16.length);
    for (let i = 0; i < pcm16.length; i++) float32[i] = pcm16[i] / 32768.0;

    const audioBuffer = outputCtx.createBuffer(1, float32.length, 24000);
    audioBuffer.copyToChannel(float32, 0);

    const src = outputCtx.createBufferSource();
    src.buffer = audioBuffer;
    src.connect(outputCtx.destination);

    const now = outputCtx.currentTime;
    if (nextPlayTime < now + 0.02) nextPlayTime = now + 0.04;
    src.start(nextPlayTime);
    nextPlayTime += audioBuffer.duration;

    activeSources.push(src);
    src.onended = () => {
      activeSources = activeSources.filter((s) => s !== src);
      if (activeSources.length === 0 && connected && callbacks.onState) {
        callbacks.onState('listening', '● Dot Ao Vivo ouvindo você... pode falar naturalmente!');
      }
    };
  }

  async function handleToolCalls(functionCalls) {
    const responses = [];
    for (const fc of functionCalls) {
      if (fc.name === 'construir_projeto_antigravity' && callbacks.onBuildTool) {
        const result = await callbacks.onBuildTool(fc.args || {});
        responses.push({
          id: fc.id,
          name: fc.name,
          response: { output: result }
        });
      }
    }
    if (responses.length && ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ toolResponse: { functionResponses: responses } }));
    }
  }

  function handleServerMessage(rawData) {
    let msg = null;
    try { msg = JSON.parse(rawData); } catch (e) { return; }

    if (msg.setupComplete) {
      setupReady = true;
      if (callbacks.onState) callbacks.onState('listening', '● Dot Ao Vivo conectado! Pode falar comigo agora...');
      return;
    }

    if (msg.toolCall && Array.isArray(msg.toolCall.functionCalls)) {
      handleToolCalls(msg.toolCall.functionCalls);
    }

    const sc = msg.serverContent;
    if (!sc) return;

    if (sc.interrupted) {
      clearAudioQueue();
      if (callbacks.onState) callbacks.onState('listening', '● Interrompido — ouvindo você!');
    }

    if (sc.inputTranscription && sc.inputTranscription.text) {
      userBuf += sc.inputTranscription.text;
      if (callbacks.onTranscript) callbacks.onTranscript('user_live', userBuf.trim());
    }

    if (sc.outputTranscription && sc.outputTranscription.text) {
      modelBuf += sc.outputTranscription.text;
      if (callbacks.onTranscript) callbacks.onTranscript('model_live', modelBuf.trim());
    }

    if (sc.modelTurn && Array.isArray(sc.modelTurn.parts)) {
      for (const part of sc.modelTurn.parts) {
        if (part.inlineData && part.inlineData.data) {
          if (callbacks.onState) callbacks.onState('speaking', '● Dot falando em tempo real... (pode interromper falando por cima!)');
          schedulePcm24k(part.inlineData.data);
        }
      }
    }

    if (sc.turnComplete) {
      if (userBuf.trim() && callbacks.onTurnFinal) callbacks.onTurnFinal('user', userBuf.trim());
      if (modelBuf.trim() && callbacks.onTurnFinal) callbacks.onTurnFinal('assistant', modelBuf.trim());
      userBuf = '';
      modelBuf = '';
    }
  }

  async function start(opts) {
    callbacks = opts || {};
    if (connected) {
      stop();
      return;
    }

    if (callbacks.onState) callbacks.onState('thinking', 'Conectando ao Gemini 3.8 Live (Dot Ao Vivo)...');

    // 1) Solicita token efêmero seguro ao servidor Flask
    const resp = await fetch('/api/live/token', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        projeto: opts.projeto,
        novo_projeto: opts.novo_projeto,
        novo_projeto_nome: opts.novo_projeto_nome,
        estilo: opts.estilo,
        voz: opts.voz || 'Aoede'
      })
    });
    const data = await resp.json();
    if (!data.ok) {
      if (data.precisa_chave && callbacks.onNeedKey) {
        callbacks.onNeedKey(data.erro);
      } else if (callbacks.onError) {
        callbacks.onError(data.erro || 'Não foi possível iniciar o Dot Live.');
      }
      if (callbacks.onState) callbacks.onState('idle');
      return;
    }

    // 2) Captura microfone com cancelamento de eco
    try {
      micStream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true
        }
      });
    } catch (e) {
      if (callbacks.onError) callbacks.onError('Permita o acesso ao microfone no navegador para usar o Dot Ao Vivo.');
      if (callbacks.onState) callbacks.onState('idle');
      return;
    }

    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    outputCtx = new AudioCtx({ sampleRate: 24000 });
    nextPlayTime = outputCtx.currentTime;

    inputCtx = new AudioCtx();
    const source = inputCtx.createMediaStreamSource(micStream);
    processor = inputCtx.createScriptProcessor(4096, 1, 1);

    // 3) Abre WebSocket direto com o token efêmero
    ws = new WebSocket(data.ws_url);
    connected = true;
    setupReady = false;

    ws.onopen = () => {
      ws.send(JSON.stringify({ setup: { model: data.model } }));
    };

    ws.onmessage = async (event) => {
      if (typeof event.data === 'string') {
        handleServerMessage(event.data);
      } else if (event.data instanceof Blob) {
        const txt = await event.data.text();
        handleServerMessage(txt);
      }
    };

    ws.onerror = () => {
      if (callbacks.onError) callbacks.onError('Erro na conexão WebSocket com o Gemini Live.');
      stop();
    };

    ws.onclose = () => {
      stop();
    };

    processor.onaudioprocess = (ev) => {
      if (!connected || !setupReady || !ws || ws.readyState !== WebSocket.OPEN) return;
      const inputData = ev.inputBuffer.getChannelData(0);
      const down = downsampleTo16k(inputData, inputCtx.sampleRate);
      const pcmBytes = floatToInt16Bytes(down);
      const b64 = bytesToBase64(pcmBytes);
      ws.send(JSON.stringify({
        realtimeInput: {
          audio: {
            data: b64,
            mimeType: 'audio/pcm;rate=16000'
          }
        }
      }));
    };

    source.connect(processor);
    processor.connect(inputCtx.destination);
  }

  function sendText(text) {
    if (connected && setupReady && ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ realtimeInput: { text } }));
      return true;
    }
    return false;
  }

  function stop() {
    const wasConnected = connected;
    connected = false;
    setupReady = false;
    clearAudioQueue();
    try { if (processor) processor.disconnect(); } catch (e) {}
    try { if (inputCtx) inputCtx.close(); } catch (e) {}
    try { if (outputCtx) outputCtx.close(); } catch (e) {}
    try { if (micStream) micStream.getTracks().forEach((t) => t.stop()); } catch (e) {}
    try { if (ws && ws.readyState === WebSocket.OPEN) ws.close(); } catch (e) {}
    ws = null; processor = null; inputCtx = null; outputCtx = null; micStream = null;
    if (wasConnected && callbacks.onState) {
      callbacks.onState('idle', 'Ligação Dot Ao Vivo encerrada. Toque na esfera para reconectar!');
    }
  }

  function isActive() { return connected; }

  return { start, stop, sendText, isActive };
})();
