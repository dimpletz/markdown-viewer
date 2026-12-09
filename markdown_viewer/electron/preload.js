/**
 * Preload script for Electron with context isolation
 * Exposes safe IPC methods to renderer process
 *
 * This script runs in a sandboxed preload context (sandbox: true), where `require` only
 * provides the `electron` module (plus events/timers/url). Anything that needs Node.js
 * (clipboard, shell, file system) therefore goes through the whitelisted, validated IPC
 * channels handled in main.js instead of being required here.
 */

const { contextBridge, ipcRenderer } = require("electron");

const SEP = process.platform === "win32" ? "\\" : "/";

// Pure-JS path helpers (the Node `path` module is not available in a sandboxed preload).
// Both separators are accepted so Windows paths work regardless of the host platform.
function lastSeparator(p) {
  return Math.max(p.lastIndexOf("/"), p.lastIndexOf("\\"));
}

function trimTrailingSeparators(p) {
  let end = p.length;
  while (end > 1 && (p[end - 1] === "/" || p[end - 1] === "\\")) end -= 1;
  return p.slice(0, end);
}

function basename(p, ext) {
  const trimmed = trimTrailingSeparators(String(p));
  let base = trimmed.slice(lastSeparator(trimmed) + 1);
  if (ext && base.endsWith(ext) && base !== ext) base = base.slice(0, -ext.length);
  return base;
}

function dirname(p) {
  const trimmed = trimTrailingSeparators(String(p));
  const index = lastSeparator(trimmed);
  if (index < 0) return ".";
  if (index === 0) return trimmed[0];
  const dir = trimmed.slice(0, index);
  return /^[A-Za-z]:$/.test(dir) ? dir + trimmed[index] : dir;
}

function extname(p) {
  const base = basename(p);
  const dot = base.lastIndexOf(".");
  return dot > 0 ? base.slice(dot) : "";
}

function join(...parts) {
  return parts
    .filter((part) => part !== "")
    .join(SEP)
    .replace(/[\\/]+/g, SEP);
}

const ALLOWED_EXTERNAL_PROTOCOLS = ["http:", "https:", "mailto:"];

// The one configuration value the renderer needs. Validated so nothing but a port number can
// ever reach the URLs the renderer builds from it.
function readBackendPort() {
  const port = Number.parseInt(process.env.BACKEND_PORT || "5000", 10);
  return Number.isInteger(port) && port > 0 && port < 65536 ? port : 5000;
}

const BACKEND_PORT = readBackendPort();

// Expose protected methods that allow the renderer process to use
// the ipcRenderer without exposing the entire object
contextBridge.exposeInMainWorld("electronAPI", {
  // Generic IPC methods
  invoke: (channel, ...args) => {
    // Whitelist allowed channels
    const validChannels = [
      "read-file",
      "save-file",
      "save-export-file",
      "show-save-dialog",
      "show-open-dialog",
      "read-image-as-dataurl",
      "open-new-window",
    ];
    if (validChannels.includes(channel)) {
      return ipcRenderer.invoke(channel, ...args);
    }
    throw new Error(`Invalid IPC channel: ${channel}`);
  },

  on: (channel, callback) => {
    // Whitelist allowed event channels
    const validChannels = [
      "open-file",
      "export-pdf",
      "export-word",
      "show-translate",
      "copy-all",
      "share-email",
    ];
    if (validChannels.includes(channel)) {
      ipcRenderer.on(channel, (_event, ...args) => callback(...args));
      return () => ipcRenderer.removeListener(channel, callback);
    }
    throw new Error(`Invalid event channel: ${channel}`);
  },

  // Utilities. Only the backend port is exposed: arbitrary environment access (and with it any
  // credential or token in the environment) is deliberately not available to the renderer.
  backendPort: BACKEND_PORT,
  platform: process.platform,

  // Clipboard access (text only; performed by the main process)
  clipboard: {
    writeText: (text) => ipcRenderer.invoke("write-clipboard", String(text)),
  },

  // Shell operations (safe subset; protocol is validated here and again in main.js)
  shell: {
    openExternal: (url) => {
      try {
        const urlObj = new URL(url);
        if (ALLOWED_EXTERNAL_PROTOCOLS.includes(urlObj.protocol)) {
          return ipcRenderer.invoke("open-external", urlObj.href);
        }
        throw new Error("Invalid protocol");
      } catch (e) {
        console.error("Invalid URL:", e);
        return Promise.reject(e);
      }
    },
  },
});

// Path utilities (pure JavaScript, no Node.js access)
contextBridge.exposeInMainWorld("path", { basename, dirname, extname, join });
