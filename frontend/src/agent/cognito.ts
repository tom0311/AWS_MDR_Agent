import { Amplify } from 'aws-amplify';
import { cognitoUserPoolsTokenProvider } from 'aws-amplify/auth/cognito';
import { fetchAuthSession, signIn, signOut } from 'aws-amplify/auth';
import { MemoryStorage, clearTokens, setTokens } from './tokenStore';

const USER_POOL_ID = import.meta.env.VITE_COGNITO_USER_POOL_ID as string | undefined;
const CLIENT_ID = import.meta.env.VITE_COGNITO_CLIENT_ID as string | undefined;

let configured = false;

export const cognitoConfigured = (): boolean => Boolean(USER_POOL_ID && CLIENT_ID);

function ensureConfigured(): void {
  if (configured) return;
  if (!USER_POOL_ID || !CLIENT_ID) {
    throw new Error('未配置 VITE_COGNITO_USER_POOL_ID / VITE_COGNITO_CLIENT_ID');
  }
  // Keep Amplify's tokens in memory only (default would be localStorage).
  cognitoUserPoolsTokenProvider.setKeyValueStorage(new MemoryStorage());
  Amplify.configure({ Auth: { Cognito: { userPoolId: USER_POOL_ID, userPoolClientId: CLIENT_ID } } });
  configured = true;
}

async function loadTokens(): Promise<boolean> {
  const session = await fetchAuthSession();
  const access = session.tokens?.accessToken?.toString();
  const id = session.tokens?.idToken?.toString();
  if (!access || !id) return false;
  setTokens({ accessToken: access, idToken: id });
  return true;
}

export async function login(username: string, password: string): Promise<void> {
  ensureConfigured();
  const out = await signIn({ username, password });
  if (!out.isSignedIn) {
    throw new Error(`登录需要额外步骤：${out.nextStep.signInStep}`);
  }
  if (!(await loadTokens())) throw new Error('登录成功但未取得 Token');
}

/** Refresh tokens from Amplify (it refreshes expired ones). Returns false if not signed in. */
export async function refreshTokens(): Promise<boolean> {
  if (!cognitoConfigured()) return false;
  ensureConfigured();
  try {
    return await loadTokens();
  } catch {
    return false;
  }
}

export async function logout(): Promise<void> {
  clearTokens();
  if (configured) await signOut();
}
