# @probative/sdk (TypeScript)

Zero dependencies. Works in Node 20+ and modern browsers (uses `fetch` and WebCrypto Ed25519).

```ts
import { Probative, verifyReceiptOffline } from "@probative/sdk";

const probative = new Probative({ baseUrl: "https://api.example.com", apiKey: process.env.PROBATIVE_KEY });
const answer = await probative.ask("How quickly do we acknowledge a complaint?");
console.log(answer.answer, answer.verification.status);

const keys = await probative.publicKeys();           // fetch once, then pin
console.log(await verifyReceiptOffline(answer.receipt, keys)); // true
```

In the browser, never ship an API key: mint a user token on your server
(`POST /v1/auth/user-tokens`) and construct the client with `{ token }`.
