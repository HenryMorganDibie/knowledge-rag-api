/**
 * Probative TypeScript SDK.
 * Receipts are verified with Ed25519 over canonical JSON (sorted keys, no
 * whitespace), byte-for-byte identical to the server's Python canonicaliser.
 */

export interface Citation {
  index: number;
  chunk_id: string;
  source_id: string;
  document_title: string | null;
  document_url: string | null;
  external_id: string | null;
  section_path: string;
  page: number | null;
  revision_id: string;
  revision_number: number | null;
  content_hash: string;
  excerpt: string;
}

export interface Receipt {
  id?: string;
  payload: Record<string, unknown>;
  signature: string;
  key_id: string;
}

export interface Verification {
  status: "verified" | "partial" | "unverified" | "abstained";
  mode: "strict" | "annotate";
  verifier: string;
  claims_total: number;
  claims_supported: number;
  claims: Array<{ index: number; status: string; reason: string; citations: number[]; score: number }>;
}

export interface Answer {
  answer: string;
  abstained: boolean;
  citations: Citation[];
  model: string | null;
  verification: Verification;
  receipt: Receipt & { id: string; issued_at: string };
}

export interface PublicKeySet {
  keys: Array<{ kid: string; x: string; public_key_base64?: string; status: string }>;
}

export class ProbativeError extends Error {
  status: number;
  detail: unknown;

  constructor(status: number, detail: unknown) {
    super(`HTTP ${status}: ${typeof detail === "string" ? detail : JSON.stringify(detail)}`);
    this.status = status;
    this.detail = detail;
  }
}

export interface ProbativeOptions {
  baseUrl: string;
  apiKey?: string;
  token?: string;
  fetch?: typeof fetch;
}

export class Probative {
  private baseUrl: string;
  private headers: Record<string, string>;
  private fetchImpl: typeof fetch;

  constructor(opts: ProbativeOptions) {
    if (!opts.apiKey && !opts.token) throw new Error("apiKey or token is required");
    this.baseUrl = opts.baseUrl.replace(/\/+$/, "");
    this.headers = opts.apiKey ? { "X-API-Key": opts.apiKey } : { Authorization: `Bearer ${opts.token}` };
    this.fetchImpl = opts.fetch ?? fetch.bind(globalThis);
  }

  private async request<T>(method: string, path: string, body?: unknown, init: RequestInit = {}): Promise<T> {
    const headers: Record<string, string> = { ...this.headers };
    let payload: BodyInit | undefined;
    if (body instanceof FormData) payload = body;
    else if (body !== undefined) {
      headers["Content-Type"] = "application/json";
      payload = JSON.stringify(body);
    }
    const res = await this.fetchImpl(this.baseUrl + path, { method, headers, body: payload, ...init });
    const text = await res.text();
    const data = text ? JSON.parse(text) : null;
    if (!res.ok) throw new ProbativeError(res.status, data?.detail ?? text);
    return data as T;
  }

  ask(query: string, opts: { topK?: number; aclGroups?: string[]; verification?: "strict" | "annotate";
                             sources?: string[]; asOf?: string; reconcile?: "auto" | "report" | "off";
                             refreshLive?: boolean } = {}) {
    return this.request<Answer>("POST", "/v1/ask", {
      query, top_k: opts.topK ?? 5, acl_groups: opts.aclGroups, verification: opts.verification,
      sources: opts.sources, as_of: opts.asOf, reconcile: opts.reconcile ?? "auto", refresh_live: opts.refreshLive ?? true,
    });
  }

  retrieve(query: string, opts: { topK?: number; aclGroups?: string[]; sources?: string[]; asOf?: string } = {}) {
    return this.request<{ chunks: Array<Record<string, unknown>> }>("POST", "/v1/retrieve", {
      query, top_k: opts.topK ?? 5, acl_groups: opts.aclGroups, sources: opts.sources, as_of: opts.asOf,
    });
  }

  createSource(source: { key: string; name: string; kind?: "documents" | "records" | "web" | "connector";
                         authority?: number; authorityLabel?: string; jurisdiction?: string; licence?: string;
                         publisher?: string; url?: string; config?: Record<string, unknown> }) {
    const { authorityLabel, ...rest } = source;
    return this.request<Record<string, unknown>>("POST", "/v1/sources", { ...rest, authority_label: authorityLabel });
  }
  listSources() { return this.request<{ sources: Array<Record<string, unknown>> }>("GET", "/v1/sources"); }
  pushRecords(sourceKey: string, records: Array<{ id: string; title?: string; fields: Record<string, unknown>;
                                                  url?: string; version?: string }>,
              opts: { mode?: "upsert" | "replace"; upstreamVersion?: string } = {}) {
    return this.request<Record<string, unknown>>("POST", `/v1/sources/${encodeURIComponent(sourceKey)}/records`, {
      records, mode: opts.mode ?? "upsert", upstream_version: opts.upstreamVersion,
    });
  }
  refreshSource(sourceKey: string) {
    return this.request<Record<string, unknown>>("POST", `/v1/sources/${encodeURIComponent(sourceKey)}/refresh`);
  }
  receiptLineage(id: string) {
    return this.request<Record<string, unknown>>("GET", `/v1/receipts/${encodeURIComponent(id)}/lineage`);
  }
  evidence(chunkId: string) { return this.request<Record<string, unknown>>("GET", `/v1/evidence/${encodeURIComponent(chunkId)}`); }

  putDocument(doc: { externalId: string; title: string; content: string; contentFormat?: "markdown" | "html" | "text";
                     aclGroups?: string[]; url?: string; metadata?: Record<string, unknown>; source?: string;
                     effectiveFrom?: string; effectiveTo?: string; supersedes?: string[] }) {
    return this.request<Record<string, unknown>>("POST", "/v1/documents", {
      external_id: doc.externalId, title: doc.title, content: doc.content,
      content_format: doc.contentFormat ?? "markdown", acl_groups: doc.aclGroups ?? [], url: doc.url,
      metadata: doc.metadata ?? {}, source: doc.source, effective_from: doc.effectiveFrom,
      effective_to: doc.effectiveTo, supersedes: doc.supersedes ?? [],
    });
  }

  uploadDocument(file: Blob, filename: string, opts: { externalId?: string; title?: string; aclGroups?: string[] } = {}) {
    const form = new FormData();
    form.append("file", file, filename);
    if (opts.externalId) form.append("external_id", opts.externalId);
    if (opts.title) form.append("title", opts.title);
    if (opts.aclGroups?.length) form.append("acl_groups", opts.aclGroups.join(","));
    return this.request<Record<string, unknown>>("POST", "/v1/documents/upload", form);
  }

  getReceipt(id: string) { return this.request<Record<string, unknown>>("GET", `/v1/receipts/${encodeURIComponent(id)}`); }
  verifyReceipt(receipt: Receipt, extra: { query?: string; answer?: string } = {}) {
    return this.request<Record<string, unknown>>("POST", "/v1/receipts/verify", {
      payload: receipt.payload, signature: receipt.signature, key_id: receipt.key_id, ...extra,
    });
  }
  publicKeys() { return this.request<PublicKeySet>("GET", "/v1/receipts/public-keys"); }
  receiptAnchor(id: string) { return this.request<Record<string, unknown>>("GET", `/v1/receipts/${encodeURIComponent(id)}/anchor`); }
  driftEvents(params: Record<string, string> = {}) {
    return this.request<Record<string, unknown>>("GET", "/v1/drift/events?" + new URLSearchParams(params));
  }
  driftReport() { return this.request<Record<string, unknown>>("GET", "/v1/drift/report"); }
  contradictions(topic?: string) { return this.request<Record<string, unknown>>("POST", "/v1/analysis/contradictions", { topic }); }
  coverageGaps() { return this.request<Record<string, unknown>>("GET", "/v1/analysis/gaps"); }
  createUserToken(subject: string, groups: string[] = [], ttlSeconds = 3600) {
    return this.request<{ token: string; expires_at: number }>("POST", "/v1/auth/user-tokens",
      { subject, groups, ttl_seconds: ttlSeconds });
  }
}

/** Canonical JSON identical to Python json.dumps(sort_keys=True, separators=(",", ":"), ensure_ascii=False). */
export function canonicalJson(value: unknown): string {
  if (value === null || typeof value !== "object") {
    if (typeof value === "number" && !Number.isInteger(value)) {
      throw new Error("canonicalJson: receipts contain integers only");
    }
    return JSON.stringify(value);
  }
  if (Array.isArray(value)) return "[" + value.map(canonicalJson).join(",") + "]";
  const obj = value as Record<string, unknown>;
  // Python sorts keys by code point; JS default sort compares UTF-16 units, which agrees outside astral planes.
  const keys = Object.keys(obj).filter((k) => obj[k] !== undefined).sort();
  return "{" + keys.map((k) => JSON.stringify(k) + ":" + canonicalJson(obj[k])).join(",") + "}";
}

function b64ToBytes(b64: string): Uint8Array {
  const normal = b64.replace(/-/g, "+").replace(/_/g, "/");
  const padded = normal + "=".repeat((4 - (normal.length % 4)) % 4);
  const bin = atob(padded);
  return Uint8Array.from(bin, (c) => c.charCodeAt(0));
}

function hex(bytes: ArrayBuffer): string {
  return Array.from(new Uint8Array(bytes), (b) => b.toString(16).padStart(2, "0")).join("");
}

/** Verify a receipt with nothing but the published public keys. Never contacts a server. */
export async function verifyReceiptOffline(receipt: Receipt, keySet: PublicKeySet): Promise<boolean> {
  const candidates = keySet.keys.filter((k) => !receipt.key_id || k.kid === receipt.key_id);
  const message = new TextEncoder().encode(canonicalJson(receipt.payload));
  let signature: Uint8Array;
  try {
    signature = b64ToBytes(receipt.signature);
  } catch {
    return false;
  }
  for (const k of candidates) {
    const raw = b64ToBytes(k.public_key_base64 ?? k.x);
    const key = await crypto.subtle.importKey("raw", raw as BufferSource, { name: "Ed25519" }, false, ["verify"]);
    if (await crypto.subtle.verify({ name: "Ed25519" }, key, signature as BufferSource, message as BufferSource)) return true;
  }
  return false;
}

/** Recompute a Merkle root from a receipt's leaf hash and proof (see GET /v1/receipts/{id}/anchor). */
export async function verifyMerkleProof(leafHash: string, proof: Array<{ position: "left" | "right"; hash: string }>,
                                        root: string): Promise<boolean> {
  const fromHex = (h: string) => Uint8Array.from(h.match(/../g) ?? [], (x) => parseInt(x, 16));
  const sha = async (parts: Uint8Array[]) => {
    const total = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
    let off = 0;
    for (const p of parts) { total.set(p, off); off += p.length; }
    return new Uint8Array(await crypto.subtle.digest("SHA-256", total));
  };
  let node = await sha([new Uint8Array([0]), fromHex(leafHash)]);
  for (const step of proof) {
    const sibling = fromHex(step.hash);
    node = await sha([new Uint8Array([1]), ...(step.position === "left" ? [sibling, node] : [node, sibling])]);
  }
  return hex(node.buffer as ArrayBuffer) === root;
}

/** Verify a Probative-Signature webhook header (t=<unix>,v1=<hex HMAC-SHA256>) over the raw body. */
export async function verifyWebhook(secret: string, rawBody: string, header: string, toleranceSeconds = 300,
                                    nowSeconds = Math.floor(Date.now() / 1000)): Promise<boolean> {
  const parts = Object.fromEntries(header.split(",").map((p) => p.split("=", 2) as [string, string]));
  const t = Number(parts.t);
  if (!Number.isFinite(t) || Math.abs(nowSeconds - t) > toleranceSeconds || !parts.v1) return false;
  const key = await crypto.subtle.importKey("raw", new TextEncoder().encode(secret), { name: "HMAC", hash: "SHA-256" },
    false, ["sign"]);
  const mac = hex(await crypto.subtle.sign("HMAC", key, new TextEncoder().encode(`${t}.${rawBody}`)));
  if (mac.length !== parts.v1.length) return false;
  let diff = 0;
  for (let i = 0; i < mac.length; i++) diff |= mac.charCodeAt(i) ^ parts.v1.charCodeAt(i);
  return diff === 0;
}
