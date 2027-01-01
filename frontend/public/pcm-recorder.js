// Hands microphone samples to the page. Used by src/lib/hooks/useLocalSpeech.ts.
class PcmRecorder extends AudioWorkletProcessor {
  process(inputs) {
    const channel = inputs[0]?.[0];
    if (channel) this.port.postMessage(channel.slice());
    return true;
  }
}
registerProcessor("pcm-recorder", PcmRecorder);
