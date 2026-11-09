// Read the received video's fps and resolution from RTCPeerConnection.getStats().
// Chrome reports framesPerSecond; Safari may not, so fps is also derived from framesDecoded.

export interface InboundVideo {
  timestamp: number // ms
  framesDecoded: number
  width: number | null
  height: number | null
  reportedFps: number | null
}

interface StatLike {
  type?: string
  kind?: string
  mediaType?: string
  timestamp?: number
  framesDecoded?: number
  frameWidth?: number
  frameHeight?: number
  framesPerSecond?: number
}

export function readInboundVideo(report: Iterable<StatLike>): InboundVideo | null {
  for (const s of report) {
    if (s.type === 'inbound-rtp' && (s.kind ?? s.mediaType) === 'video') {
      return {
        timestamp: s.timestamp ?? 0,
        framesDecoded: s.framesDecoded ?? 0,
        width: s.frameWidth ?? null,
        height: s.frameHeight ?? null,
        reportedFps: s.framesPerSecond ?? null,
      }
    }
  }
  return null
}

/** Frames per second between two samples (null if not computable). */
export function computeFps(prev: InboundVideo | null, cur: InboundVideo): number | null {
  if (cur.reportedFps != null) return cur.reportedFps
  if (!prev || cur.timestamp <= prev.timestamp) return null
  return ((cur.framesDecoded - prev.framesDecoded) * 1000) / (cur.timestamp - prev.timestamp)
}
