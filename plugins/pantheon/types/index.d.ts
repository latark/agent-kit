export type WaitingItem = { kind: string; text: string; where: string }
export type View = { at: number; now: number; items: WaitingItem[]; problem: string }

declare module 'claude-code' {
  interface PluginState {
    pantheon: { waiting: Shaped<View>; waitingCards: Shaped<boolean> }
  }
}
