// Keeps the screen on while streaming. The browser drops the lock when the page is hidden,
// so it is requested again when the page becomes visible.

export class ScreenWakeLock {
  private sentinel: WakeLockSentinel | null = null
  private active = false

  private readonly onVisibility = () => {
    if (this.active && document.visibilityState === 'visible') void this.request()
  }

  get supported(): boolean {
    return 'wakeLock' in navigator
  }

  async acquire(): Promise<void> {
    this.active = true
    document.addEventListener('visibilitychange', this.onVisibility)
    await this.request()
  }

  async release(): Promise<void> {
    this.active = false
    document.removeEventListener('visibilitychange', this.onVisibility)
    const sentinel = this.sentinel
    this.sentinel = null
    await sentinel?.release().catch(() => undefined)
  }

  private async request(): Promise<void> {
    if (!this.supported || (this.sentinel && !this.sentinel.released)) return
    try {
      this.sentinel = await navigator.wakeLock.request('screen')
    } catch {
      // Not allowed right now (e.g. page hidden or low battery); retried on next visibility.
    }
  }
}
