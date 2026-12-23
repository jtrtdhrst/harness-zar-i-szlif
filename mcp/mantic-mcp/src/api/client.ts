import axios, { AxiosInstance, AxiosError } from 'axios';
import { ErrorCode, McpError } from '../errors.js';
import type { OAuth2Token } from '../types/index.js';

export type MauticAuthMode = 'refresh_token' | 'client_credentials';

export class MauticApiClient {
  public v1: AxiosInstance;
  public v2: AxiosInstance;
  private token: OAuth2Token | null = null;
  private authMode: MauticAuthMode | null = null;
  private baseUrl: string;
  private clientId: string;
  private clientSecret: string;
  private tokenEndpoint: string;

  constructor(config: {
    baseUrl: string;
    clientId: string;
    clientSecret: string;
    tokenEndpoint: string;
  }) {
    this.baseUrl = config.baseUrl;
    this.clientId = config.clientId;
    this.clientSecret = config.clientSecret;
    this.tokenEndpoint = config.tokenEndpoint;

    // v1 API instance (FOSRestBundle - existing endpoints)
    this.v1 = axios.create({
      baseURL: this.baseUrl,
      timeout: 30000,
    });

    // v2 API instance (API Platform - new Mautic 7 endpoints)
    const v2BaseUrl = this.baseUrl.replace(/\/?$/, '').replace(/\/api\/?$/, '') + '/api/v2/';
    this.v2 = axios.create({
      baseURL: v2BaseUrl,
      timeout: 30000,
      headers: {
        'Accept': 'application/ld+json',
        'Content-Type': 'application/ld+json',
      },
    });

    this.setupInterceptors(this.v1);
    this.setupInterceptors(this.v2);
  }

  /** Configured Mautic base URL, for read-only identity reporting. */
  getBaseUrl(): string {
    return this.baseUrl;
  }

  private setupInterceptors(instance: AxiosInstance) {
    // Request interceptor to add authorization header
    instance.interceptors.request.use(async (config) => {
      await this.ensureValidToken();
      if (this.token) {
        config.headers.Authorization = `Bearer ${this.token.access_token}`;
      }
      return config;
    });

    // Response interceptor to handle token refresh
    instance.interceptors.response.use(
      (response) => response,
      async (error: AxiosError) => {
        if (error.response?.status === 401 && this.token?.refresh_token) {
          try {
            await this.refreshToken();
            const originalRequest = error.config;
            if (originalRequest) {
              originalRequest.headers.Authorization = `Bearer ${this.token?.access_token}`;
              return instance.request(originalRequest);
            }
          } catch (refreshError) {
            console.error('Token refresh failed:', refreshError);
          }
        }
        return Promise.reject(error);
      }
    );
  }

  private async ensureValidToken() {
    if (!this.token || Date.now() >= this.token.expires_at) {
      if (this.token?.refresh_token) {
        await this.refreshToken();
      } else {
        await this.getAccessToken();
      }
    }
  }

  private async getAccessToken() {
    try {
      // Kolejnosc: refresh_token (flow authorization_code) -> client_credentials.
      const refreshToken = process.env.MAUTIC_REFRESH_TOKEN;
      this.authMode = refreshToken ? 'refresh_token' : 'client_credentials';
      const body: Record<string, string> = refreshToken
        ? { grant_type: 'refresh_token', refresh_token: refreshToken }
        : { grant_type: 'client_credentials' };
      body.client_id = this.clientId;
      body.client_secret = this.clientSecret;
      const response = await axios.post(this.tokenEndpoint, body, {
        headers: {
          'Content-Type': 'application/x-www-form-urlencoded',
        },
      });

      this.token = {
        access_token: response.data.access_token,
        refresh_token: response.data.refresh_token,
        expires_at: Date.now() + (response.data.expires_in * 1000) - 60000,
        token_type: response.data.token_type || 'Bearer',
      };
    } catch (error) {
      console.error('Failed to get access token:', error);
      throw new McpError(ErrorCode.InternalError, 'Failed to authenticate with Mautic API');
    }
  }

  private async refreshToken() {
    if (!this.token?.refresh_token) {
      await this.getAccessToken();
      return;
    }

    try {
      const response = await axios.post(this.tokenEndpoint, {
        grant_type: 'refresh_token',
        refresh_token: this.token.refresh_token,
        client_id: this.clientId,
        client_secret: this.clientSecret,
      }, {
        headers: {
          'Content-Type': 'application/x-www-form-urlencoded',
        },
      });

      this.token = {
        access_token: response.data.access_token,
        refresh_token: response.data.refresh_token || this.token.refresh_token,
        expires_at: Date.now() + (response.data.expires_in * 1000) - 60000,
        token_type: response.data.token_type || 'Bearer',
      };
    } catch (error) {
      console.error('Failed to refresh token:', error);
      await this.getAccessToken();
    }
  }

  /**
   * Parse API Platform v2 collection response.
   *
   * API Platform emits the Hydra keys as `hydra:member`/`hydra:totalItems` in
   * older versions and as `member`/`totalItems` (compact JSON-LD) in the
   * version shipped with Mautic 7.2.x, so both shapes are accepted.
   */
  parseV2Collection<T>(data: any): { items: T[]; total: number } {
    const member = data?.['hydra:member'] ?? data?.member;
    if (Array.isArray(member)) {
      return {
        items: member,
        total: data['hydra:totalItems'] ?? data.totalItems ?? member.length,
      };
    }
    if (Array.isArray(data)) {
      return { items: data, total: data.length };
    }
    return { items: [data], total: 1 };
  }

  /**
   * Explain an API failure without hiding Mautic's own message.
   *
   * Mautic 7.2.x accepts OAuth client-credentials tokens on the v1 API but
   * rejects them on API v2 (API Platform) with 401 "Invalid credentials."
   * because the v2 authenticator cannot resolve a user for a client-only
   * token (upstream mautic/mautic#17611). API v2 therefore needs a user-bound
   * OAuth token from the authorization_code grant (MAUTIC_REFRESH_TOKEN);
   * this method reports that prerequisite instead of a bare 401. It never
   * retries without authorization or fabricates data.
   */
  describeError(error: AxiosError): string {
    const message = MauticApiClient.extractErrorMessage(error);
    const url = `${error.config?.baseURL ?? ''}${error.config?.url ?? ''}`;
    if (error.response?.status === 401 && url.includes('/api/v2')) {
      const prerequisite = this.authMode === 'refresh_token'
        ? 'the configured MAUTIC_REFRESH_TOKEN was rejected; re-authorize the OAuth client for a Mautic user with project permissions'
        : 'set MAUTIC_REFRESH_TOKEN from an OAuth authorization_code grant for a Mautic user with project permissions (Mautic 7.2.x rejects client_credentials tokens on /api/v2: mautic/mautic#17611)';
      return `${message} API v2 requires a user-bound OAuth token: ${prerequisite}.`;
    }
    return message;
  }

  /**
   * Extract error message from either v1 or v2 API error responses
   */
  static extractErrorMessage(error: AxiosError): string {
    const data = error.response?.data as any;
    return data?.errors?.[0]?.message ||
           data?.error?.message ||
           data?.message ||
           data?.['hydra:description'] ||
           data?.detail ||
           error.message;
  }
}
