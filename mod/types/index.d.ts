/** True while the page is open outside the app and its link is shown above the prompt. */
export type LinkShown = boolean

declare module 'claude-code' {
  interface PluginState {
    'second-brain-lens': { isLinkShown: LinkShown }
  }
}
