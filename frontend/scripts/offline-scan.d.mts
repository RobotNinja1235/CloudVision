/**
 * Types for the offline scan.
 *
 * The scanner itself stays plain `.mjs` because `npm run check:offline` runs
 * it with node directly, before and independently of any build step - a gate
 * that needed the toolchain it is checking would be a poor gate.
 */

export interface AllowedHost {
  host: string;
  why: string;
}

export declare const ALLOWED: AllowedHost[];

export interface ScanResult {
  /** Hosts seen that are not on the allowlist. */
  hosts: string[];
  /** Literal absolute URLs handed to a networking primitive. */
  requests: string[];
}

export declare function scanText(text: string): ScanResult;

export interface AggregateResult {
  /** Unexpected host to the files it appeared in. */
  hosts: Map<string, string[]>;
  /** Requested absolute URL to the files it appeared in. */
  requests: Map<string, string[]>;
  ok: boolean;
}

export declare function scanSources(sources: { name: string; text: string }[]): AggregateResult;
