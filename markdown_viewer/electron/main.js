/**
 * Main Electron process
 */

const {
  app,
  BrowserWindow,
  Menu,
  dialog,
  ipcMain,
  clipboard,
  session,
  shell,
} = require("electron");
const path = require("path");
const fs = require("fs");
const { pathToFileURL } = require("url");

let mainWindow;
const BACKEND_PORT = process.env.BACKEND_PORT || 5000;
const BACKEND_URL = `http://localhost:${BACKEND_PORT}`;

const DESKTOP_TOKEN_ENV = "MARKDOWN_VIEWER_DESKTOP_TOKEN";
const DESKTOP_TOKEN_HEADER = "X-MDV-Desktop-Token";
const ALLOWED_EXTERNAL_PROTOCOLS = new Set(["http:", "https:", "mailto:"]);
const RENDERER_URL_PREFIX = `${pathToFileURL(path.join(__dirname, "renderer")).href}/`;

// The per-launch token authenticates this app to the backend (see markdown_viewer/desktop_auth.py).
// It lives only in this process: it is removed from the environment before any window (and thus
// any renderer process) is created, and it is attached to requests here, never exposed to the page.
const desktopToken = process.env[DESKTOP_TOKEN_ENV] || "";
delete process.env[DESKTOP_TOKEN_ENV];

/** True when the URL belongs to the application's own bundled renderer. */
function isTrustedRendererUrl(url) {
  return typeof url === "string" && url.startsWith(RENDERER_URL_PREFIX);
}

/** IPC is only honoured for the top-level frame of the bundled renderer. */
function isTrustedSender(event) {
  const frame = event.senderFrame;
  return (
    Boolean(frame) &&
    frame === event.sender.mainFrame &&
    isTrustedRendererUrl(frame.url)
  );
}

function handleTrusted(channel, handler) {
  ipcMain.handle(channel, (event, ...args) => {
    if (!isTrustedSender(event)) {
      throw new Error(`Rejected IPC call on '${channel}' from an untrusted sender`);
    }
    return handler(event, ...args);
  });
}

/** Opens http(s) and mailto links in the system browser; every other scheme is refused. */
function openExternalSafely(url) {
  try {
    const parsed = new URL(url);
    if (!ALLOWED_EXTERNAL_PROTOCOLS.has(parsed.protocol)) return false;
    shell.openExternal(parsed.href);
    return true;
  } catch {
    return false;
  }
}

/** Adds the desktop token to backend requests made by the bundled renderer only. */
function installBackendAuthentication() {
  if (!desktopToken) {
    console.warn(
      `${DESKTOP_TOKEN_ENV} is not set: backend requests will be rejected. ` +
        "Start the app with 'python -m markdown_viewer --desktop'.",
    );
    return;
  }
  session.defaultSession.webRequest.onBeforeSendHeaders(
    { urls: [`${BACKEND_URL}/api/*`] },
    (details, callback) => {
      const headers = { ...details.requestHeaders };
      if (isTrustedRendererUrl(details.frame?.url)) {
        headers[DESKTOP_TOKEN_HEADER] = desktopToken;
      }
      callback({ requestHeaders: headers });
    },
  );
}

/** Applies to every window: no foreign navigation, no new windows, no webviews. */
function restrictNavigation(contents) {
  contents.setWindowOpenHandler(({ url }) => {
    openExternalSafely(url);
    return { action: "deny" };
  });
  const guard = (event, url) => {
    if (isTrustedRendererUrl(url)) return;
    event.preventDefault();
    openExternalSafely(url);
  };
  contents.on("will-navigate", guard);
  contents.on("will-redirect", guard);
  contents.on("will-attach-webview", (event) => event.preventDefault());
}

app.on("web-contents-created", (_event, contents) => restrictNavigation(contents));

/**
 * Validates that a file path is within the allowed directory.
 * Returns { valid: true, resolvedPath } or { valid: false, error }.
 */
function validateFilePath(filePath) {
  if (typeof filePath !== "string" || filePath === "") {
    return { valid: false, error: "Invalid path" };
  }
  const os = require("os");
  const allowedDir = process.env.ALLOWED_DOCUMENTS_DIR || os.homedir();
  const resolvedPath = path.resolve(filePath);
  const resolvedAllowed = path.resolve(allowedDir);

  const normalizedPath = resolvedPath.toLowerCase();
  const normalizedAllowed = (
    resolvedAllowed.endsWith(path.sep)
      ? resolvedAllowed
      : resolvedAllowed + path.sep
  ).toLowerCase();

  if (!normalizedPath.startsWith(normalizedAllowed)) {
    return {
      valid: false,
      error: "Access denied: path outside allowed directory",
    };
  }
  return { valid: true, resolvedPath };
}

function createWindow() {
  // Create the browser window
  mainWindow = new BrowserWindow({
    width: 1200,
    height: 800,
    webPreferences: {
      nodeIntegration: false,
      contextIsolation: true,
      sandbox: true,
      preload: path.join(__dirname, "preload.js"),
    },
    icon: path.join(__dirname, "assets", "icon.png"),
  });

  // Load the index.html
  mainWindow.loadFile(path.join(__dirname, "renderer", "index.html"));

  // Create application menu
  createMenu();

  // Open DevTools in development
  if (process.env.NODE_ENV === "development") {
    mainWindow.webContents.openDevTools();
  }

  mainWindow.on("closed", function () {
    mainWindow = null;
  });
}

function createMenu() {
  const template = [
    {
      label: "File",
      submenu: [
        {
          label: "Open",
          accelerator: "CmdOrCtrl+O",
          click: () => {
            openFile();
          },
        },
        {
          label: "Export",
          submenu: [
            {
              label: "Export as PDF",
              click: () => {
                mainWindow.webContents.send("export-pdf");
              },
            },
            {
              label: "Export as Word",
              click: () => {
                mainWindow.webContents.send("export-word");
              },
            },
          ],
        },
        { type: "separator" },
        {
          label: "Exit",
          accelerator: "CmdOrCtrl+Q",
          click: () => {
            app.quit();
          },
        },
      ],
    },
    {
      label: "Edit",
      submenu: [
        { role: "undo" },
        { role: "redo" },
        { type: "separator" },
        { role: "cut" },
        { role: "copy" },
        { role: "paste" },
        { role: "selectAll" },
      ],
    },
    {
      label: "View",
      submenu: [
        { role: "reload" },
        { role: "forceReload" },
        { role: "toggleDevTools" },
        { type: "separator" },
        { role: "resetZoom" },
        { role: "zoomIn" },
        { role: "zoomOut" },
        { type: "separator" },
        { role: "togglefullscreen" },
      ],
    },
    {
      label: "Tools",
      submenu: [
        {
          label: "Translate",
          click: () => {
            mainWindow.webContents.send("show-translate");
          },
        },
        {
          label: "Copy All",
          accelerator: "CmdOrCtrl+Shift+C",
          click: () => {
            mainWindow.webContents.send("copy-all");
          },
        },
        {
          label: "Share via Email",
          click: () => {
            mainWindow.webContents.send("share-email");
          },
        },
      ],
    },
    {
      label: "Help",
      submenu: [
        {
          label: "Documentation",
          click: () => {
            require("electron").shell.openExternal(
              "https://github.com/dimpletz/markdown-viewer",
            );
          },
        },
        {
          label: "About",
          click: () => {
            dialog.showMessageBox(mainWindow, {
              type: "info",
              title: "About Markdown Viewer",
              message: `Markdown Viewer v${app.getVersion()}`,
              detail:
                "Advanced markdown viewer with translation, diagram rendering, and export capabilities.",
            });
          },
        },
      ],
    },
  ];

  const menu = Menu.buildFromTemplate(template);
  Menu.setApplicationMenu(menu);
}

async function openFile() {
  const result = await dialog.showOpenDialog(mainWindow, {
    properties: ["openFile"],
    filters: [
      { name: "Markdown", extensions: ["md", "markdown", "mdown"] },
      { name: "All Files", extensions: ["*"] },
    ],
  });

  if (!result.canceled && result.filePaths.length > 0) {
    const filePath = result.filePaths[0];
    mainWindow.webContents.send("open-file", filePath);
  }
}

// IPC handlers
handleTrusted("read-file", async (event, filePath) => {
  try {
    const validation = validateFilePath(filePath);
    if (!validation.valid) {
      return { success: false, error: validation.error };
    }
    const content = fs.readFileSync(validation.resolvedPath, "utf-8");
    return { success: true, content };
  } catch (error) {
    return { success: false, error: error.message };
  }
});

handleTrusted("save-file", async (event, filePath, content) => {
  try {
    const validation = validateFilePath(filePath);
    if (!validation.valid) {
      return { success: false, error: validation.error };
    }
    fs.writeFileSync(validation.resolvedPath, content, "utf-8");
    return { success: true };
  } catch (error) {
    return { success: false, error: error.message };
  }
});

handleTrusted("show-save-dialog", async (event, options) => {
  return await dialog.showSaveDialog(mainWindow, options);
});

handleTrusted("show-open-dialog", async (event, options) => {
  return await dialog.showOpenDialog(mainWindow, options);
});

handleTrusted("save-export-file", async (event, filePath, data) => {
  try {
    const validation = validateFilePath(filePath);
    if (!validation.valid) {
      return { success: false, error: validation.error };
    }
    fs.writeFileSync(validation.resolvedPath, Buffer.from(data));
    return { success: true };
  } catch (error) {
    return { success: false, error: error.message };
  }
});

const IMAGE_EXTENSIONS = new Set([
  ".png",
  ".jpg",
  ".jpeg",
  ".gif",
  ".webp",
  ".svg",
  ".bmp",
  ".ico",
]);
const IMAGE_MIME = {
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".gif": "image/gif",
  ".webp": "image/webp",
  ".svg": "image/svg+xml",
  ".bmp": "image/bmp",
  ".ico": "image/x-icon",
};

handleTrusted("read-image-as-dataurl", async (event, filePath) => {
  try {
    const validation = validateFilePath(filePath);
    if (!validation.valid) {
      return { success: false, error: validation.error };
    }
    const ext = path.extname(validation.resolvedPath).toLowerCase();
    if (!IMAGE_EXTENSIONS.has(ext)) {
      return { success: false, error: "Unsupported image type" };
    }
    const data = fs.readFileSync(validation.resolvedPath);
    const mime = IMAGE_MIME[ext] || "application/octet-stream";
    return {
      success: true,
      dataUrl: `data:${mime};base64,${data.toString("base64")}`,
    };
  } catch (error) {
    return { success: false, error: error.message };
  }
});

const MAX_CLIPBOARD_CHARS = 50 * 1024 * 1024;

// The sandboxed preload cannot use clipboard/shell itself, so it asks the main process.
handleTrusted("write-clipboard", async (event, text) => {
  if (typeof text !== "string" || text.length > MAX_CLIPBOARD_CHARS) {
    return { success: false, error: "Invalid clipboard text" };
  }
  clipboard.writeText(text);
  return { success: true };
});

handleTrusted("open-external", async (event, url) => {
  if (typeof url !== "string" || !openExternalSafely(url)) {
    return { success: false, error: "Invalid protocol" };
  }
  return { success: true };
});

handleTrusted("open-new-window", async (event, filePath) => {
  const validation = validateFilePath(filePath);
  if (!validation.valid) {
    throw new Error(validation.error);
  }
  const win = new BrowserWindow({
    width: 1200,
    height: 800,
    webPreferences: {
      nodeIntegration: false,
      contextIsolation: true,
      sandbox: true,
      preload: path.join(__dirname, "preload.js"),
    },
  });
  win.loadFile(path.join(__dirname, "renderer", "index.html"));
  win.webContents.once("did-finish-load", () => {
    if (!win.isDestroyed()) {
      win.webContents.send("open-file", validation.resolvedPath);
    }
  });
});

app.whenReady().then(() => {
  installBackendAuthentication();
  createWindow();

  // Handle file argument from command line
  if (process.env.MARKDOWN_FILE) {
    setTimeout(() => {
      mainWindow.webContents.send("open-file", process.env.MARKDOWN_FILE);
    }, 1000);
  }

  app.on("activate", function () {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on("window-all-closed", function () {
  if (process.platform !== "darwin") app.quit();
});
