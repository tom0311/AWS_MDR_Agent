/**
 * In-memory token holder. Tokens are never written to localStorage/sessionStorage
 * and never logged.
 */
let accessToken = '';
let idToken = '';

export function setTokens(tokens: { accessToken: string; idToken: string }): void {
  accessToken = tokens.accessToken;
  idToken = tokens.idToken;
}

export function clearTokens(): void {
  accessToken = '';
  idToken = '';
}

export const getAccessToken = (): string => accessToken;
export const getIdToken = (): string => idToken;

/** Minimal in-memory storage for Amplify's Cognito token provider. */
export class MemoryStorage {
  private data = new Map<string, string>();
  async setItem(key: string, value: string): Promise<void> {
    this.data.set(key, value);
  }
  async getItem(key: string): Promise<string | null> {
    return this.data.get(key) ?? null;
  }
  async removeItem(key: string): Promise<void> {
    this.data.delete(key);
  }
  async clear(): Promise<void> {
    this.data.clear();
  }
}
