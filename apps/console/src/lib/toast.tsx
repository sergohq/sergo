import { notifications } from "@mantine/notifications";

// toast("...") from anywhere replaces alert(): "error" for failures, "ok" for confirmations.
// Calls made before the first render queue in the Mantine notifications store and show on mount.
export function toast(msg: string, kind: "error" | "ok" = "error") {
  notifications.show({
    message: msg,
    color: kind === "error" ? "red" : "green",
    withBorder: true,
  });
}
