/* AudioWorklet processor: captures mono Float32 PCM frames off the main thread. */
class PcmRecorderProcessor extends AudioWorkletProcessor {
  process(inputs) {
    const input = inputs && inputs[0];
    if (input && input.length > 0 && input[0] && input[0].length > 0) {
      const ch0 = input[0];
      const copy = new Float32Array(ch0.length);
      if (input.length > 1 && input[1] && input[1].length === ch0.length) {
        const ch1 = input[1];
        for (let i = 0; i < ch0.length; i++) {
          copy[i] = 0.5 * (ch0[i] + ch1[i]);
        }
      } else {
        copy.set(ch0);
      }
      this.port.postMessage(copy, [copy.buffer]);
    }
    return true;
  }
}

registerProcessor("pcm-recorder-processor", PcmRecorderProcessor);
