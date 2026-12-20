import { ApiError } from "../../../api/client";
import { messageFor } from "../../../lib/messages";

export const errorText = (e: unknown) =>
  e instanceof ApiError && ["invalid_index", "index_exists", "index_in_use", "index_building", "index_not_built",
    "invalid_overrides", "invalid_opensearch", "opensearch_check_failed", "index_not_on_cluster",
    "opensearch_in_use"].includes(e.code) ? e.message : messageFor(e);
