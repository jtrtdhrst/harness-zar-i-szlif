import { createHash, randomBytes } from 'node:crypto';
import { describe, expect, it } from '@jest/globals';
import {
  OPERATOR_OPERATIONS,
  parseOperatorPrincipals,
  verifyOperatorPrincipal,
} from '../lib/operator-auth.js';

function token(): string {
  return randomBytes(32).toString('base64url');
}

function fingerprint(value: string): string {
  return createHash('sha256').update(value).digest('hex');
}

const TARGET = '8byf8qjxdixpwp7lsnr8zpto';
const WEB_APP = 'web-app-12345678';

function entry(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    id: 'mautic-operator',
    token_sha256: 'a'.repeat(64),
    target_uuid: TARGET,
    operations: ['get_service', 'service.update'],
    ...overrides,
  };
}

describe('fixed-target operator principals', () => {
  it('is disabled for an absent or empty variable', () => {
    expect(parseOperatorPrincipals(undefined)).toEqual([]);
    expect(parseOperatorPrincipals('')).toEqual([]);
  });

  it('requires strict, unique, well-formed configuration', () => {
    expect(() => parseOperatorPrincipals('{broken')).toThrow('JSON array');
    expect(() => parseOperatorPrincipals('[]')).toThrow('1–16');
    expect(() => parseOperatorPrincipals(JSON.stringify([entry({ id: 'Op' })]))).toThrow(
      'id is invalid',
    );
    expect(() => parseOperatorPrincipals(JSON.stringify([entry({ token_sha256: 'abc' })]))).toThrow(
      'token_sha256 is invalid',
    );
    expect(() => parseOperatorPrincipals(JSON.stringify([entry({ target_uuid: 'x' })]))).toThrow(
      'target_uuid is invalid',
    );
    expect(() => parseOperatorPrincipals(JSON.stringify([entry({ operations: [] })]))).toThrow(
      'operations must be a non-empty array',
    );
    expect(() =>
      parseOperatorPrincipals(JSON.stringify([entry({ operations: ['service.delete'] })])),
    ).toThrow('unknown operation');
    expect(() =>
      parseOperatorPrincipals(
        JSON.stringify([entry({ operations: ['get_service', 'get_service'] })]),
      ),
    ).toThrow('duplicate operation');
    expect(() => parseOperatorPrincipals(JSON.stringify([entry({ write: true })]))).toThrow(
      'may only contain',
    );
    expect(() =>
      parseOperatorPrincipals(JSON.stringify([entry({ web_application_uuid: WEB_APP })])),
    ).toThrow('requires service.restart_web');
    expect(() =>
      parseOperatorPrincipals(JSON.stringify([entry({ operations: ['service.restart_web'] })])),
    ).toThrow('needs a valid web_application_uuid');
    expect(() =>
      parseOperatorPrincipals(JSON.stringify([entry(), entry({ token_sha256: 'b'.repeat(64) })])),
    ).toThrow('Duplicate operator principal identity');
    expect(() =>
      parseOperatorPrincipals(JSON.stringify([entry(), entry({ id: 'second' })])),
    ).toThrow('Duplicate operator principal identity');
  });

  it('accepts the full fixed operation set with an exact web application', () => {
    const [principal] = parseOperatorPrincipals(
      JSON.stringify([
        entry({ operations: [...OPERATOR_OPERATIONS], web_application_uuid: WEB_APP }),
      ]),
    );
    expect(principal.targetUuid).toBe(TARGET);
    expect([...principal.operations]).toEqual([...OPERATOR_OPERATIONS]);
    expect(principal.webApplicationUuid).toBe(WEB_APP);
  });

  it('recognizes only each principal own high-entropy bearer', () => {
    const operator = token();
    const other = token();
    const principals = parseOperatorPrincipals(
      JSON.stringify([
        entry({ token_sha256: fingerprint(operator) }),
        entry({ id: 'second', token_sha256: fingerprint(other) }),
      ]),
    );
    expect(verifyOperatorPrincipal('Bearer ' + operator, principals)).toBe('mautic-operator');
    expect(verifyOperatorPrincipal('Bearer ' + other, principals)).toBe('second');
    expect(verifyOperatorPrincipal('Bearer ' + token(), principals)).toBeNull();
    expect(verifyOperatorPrincipal(operator, principals)).toBeNull();
    expect(verifyOperatorPrincipal('Bearer short', principals)).toBeNull();
    expect(verifyOperatorPrincipal(null, principals)).toBeNull();
    expect(verifyOperatorPrincipal('Bearer ' + operator, [])).toBeNull();
  });
});
