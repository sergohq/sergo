/**
 * The handwritten types of what the API returns, one module per part of the API. Everything is
 * exported here, so a screen imports from "api/types" wherever the type lives. `contract.ts`
 * checks them against the types generated from the API (openapi.d.ts) at compile time.
 */
export type * from "./base";
export type * from "./accounts";
export type * from "./folders";
export type * from "./documents";
export type * from "./processing";
export type * from "./search";
export type * from "./keys";
export type * from "./notices";
export type * from "./admin";
export type * from "./adminProcessing";
export type * from "./adminSearch";
