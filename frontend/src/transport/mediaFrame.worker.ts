import { processMediaFrame, type MediaJob } from './mediaFrame'

self.onmessage = (event: MessageEvent<MediaJob>) => {
  const job = event.data
  try {
    self.postMessage({ seq: job.seq, value: processMediaFrame(job) })
  } catch {
    self.postMessage({ seq: job.seq, failed: true })
  }
}
