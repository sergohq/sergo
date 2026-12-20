/**
 * The mock API (`npm run dev:mock`): one module per part of the API. A request goes to the first
 * handler that matches, and the parts do not share paths, so their order here does not matter.
 */
import { accountHandlers } from "./account";
import { adminHandlers } from "./admin";
import { noticesHandlers } from "./notices";
import { foldersHandlers } from "./folders";
import { documentsHandlers } from "./documents";
import { keysHandlers } from "./keys";
import { searchHandlers } from "./search";
import { adminProcessingHandlers } from "./adminProcessing";
import { adminSearchHandlers } from "./adminSearch";

export const handlers = [
  ...accountHandlers,
  ...adminHandlers,
  ...noticesHandlers,
  ...foldersHandlers,
  ...documentsHandlers,
  ...keysHandlers,
  ...searchHandlers,
  ...adminProcessingHandlers,
  ...adminSearchHandlers,
];
