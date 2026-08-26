/**
 * capture-processor — AudioWorklet that converts mic float32 samples to
 * int16 PCM frames and posts them to the main thread.
 *
 * The node stays in the graph at all times; `enabled=false` mutes capture
 * (half-duplex guard while the agent is speaking) without tearing down
 * the pipeline, so re-enabling is instantaneous.
 */
class CaptureProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.enabled = true;
    this.port.onmessage = (event) => {
      if (event.data && event.data.type === 'enable') {
        this.enabled = Boolean(event.data.value);
      }
    };
  }

  process(inputs) {
    const channel = inputs[0] && inputs[0][0];
    if (!channel) return true;

    if (this.enabled) {
      const pcm = new Int16Array(channel.length);
      for (let i = 0; i < channel.length; i++) {
        const s = Math.max(-1, Math.min(1, channel[i]));
        pcm[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
      }
      // transfer ownership — zero copy
      this.port.postMessage(pcm.buffer, [pcm.buffer]);
    }
    return true;
  }
}

registerProcessor('capture-processor', CaptureProcessor);
