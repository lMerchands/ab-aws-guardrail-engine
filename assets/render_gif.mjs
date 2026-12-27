#!/usr/bin/env node
/**
 * Deterministic renderer: captures frames from assets/architecture-diagram.html
 * using headless Chrome DevTools Protocol and compiles a crisp GIF via ffmpeg.
 */

import { spawn, execFileSync } from "node:child_process";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const WIDTH = 1200;
const HEIGHT = 675;
const FPS = 20;
const DURATION_SEC = 6.0;
const TOTAL_FRAMES = Math.round(FPS * DURATION_SEC);
const CHROME_BIN = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";

function startStaticServer(rootDir) {
  return new Promise((resolve) => {
    const server = http.createServer((req, res) => {
      const cleanPath = (req.url || "/").split("?")[0];
      const filePath = path.join(rootDir, cleanPath === "/" ? "architecture-diagram.html" : cleanPath);
      if (!fs.existsSync(filePath)) {
        res.writeHead(404);
        res.end("Not found");
        return;
      }
      const ext = path.extname(filePath);
      const contentType = ext === ".html" ? "text/html; charset=utf-8" : "application/octet-stream";
      res.writeHead(200, { "Content-Type": contentType });
      fs.createReadStream(filePath).pipe(res);
    });
    server.listen(0, "127.0.0.1", () => {
      resolve({ server, port: server.address().port });
    });
  });
}

async function waitForDevTools(port, timeoutMs = 15000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    try {
      const res = await fetch(`http://127.0.0.1:${port}/json/list`);
      if (res.ok) {
        const targets = await res.json();
        const page = targets.find((t) => t.type === "page" && t.webSocketDebuggerUrl);
        if (page) return page.webSocketDebuggerUrl;
      }
    } catch {
      // Chrome still booting
    }
    await new Promise((r) => setTimeout(r, 150));
  }
  throw new Error("Timed out waiting for Chrome DevTools Protocol");
}

function createCdpClient(wsUrl) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(wsUrl);
    let nextId = 1;
    const pending = new Map();

    ws.addEventListener("open", () => {
      const send = (method, params = {}) =>
        new Promise((res, rej) => {
          const id = nextId++;
          pending.set(id, { res, rej });
          ws.send(JSON.stringify({ id, method, params }));
        });
      resolve({ ws, send });
    });

    ws.addEventListener("message", (event) => {
      const msg = JSON.parse(event.data);
      if (msg.id && pending.has(msg.id)) {
        const { res, rej } = pending.get(msg.id);
        pending.delete(msg.id);
        if (msg.error) rej(new Error(msg.error.message));
        else res(msg.result);
      }
    });

    ws.addEventListener("error", reject);
  });
}

async function main() {
  const framesDir = fs.mkdtempSync(path.join(os.tmpdir(), "ab-gif-frames-"));
  const chromeProfile = fs.mkdtempSync(path.join(os.tmpdir(), "ab-chrome-prof-"));
  const { server, port: httpPort } = await startStaticServer(__dirname);
  const debugPort = 9222 + Math.floor(Math.random() * 500);

  const chrome = spawn(
    CHROME_BIN,
    [
      "--headless=new",
      "--disable-gpu",
      "--no-first-run",
      "--no-default-browser-check",
      "--hide-scrollbars",
      `--user-data-dir=${chromeProfile}`,
      `--remote-debugging-port=${debugPort}`,
      `--window-size=${WIDTH},${HEIGHT}`,
      "about:blank"
    ],
    { stdio: "ignore" }
  );

  try {
    const wsUrl = await waitForDevTools(debugPort);
    const { ws, send } = await createCdpClient(wsUrl);

    await send("Page.enable");
    await send("Emulation.setDeviceMetricsOverride", {
      width: WIDTH,
      height: HEIGHT,
      deviceScaleFactor: 1,
      mobile: false
    });

    await send("Page.navigate", {
      url: `http://127.0.0.1:${httpPort}/architecture-diagram.html?capture=1`
    });

    // Wait for React to mount and expose window.__renderFrame
    for (let i = 0; i < 60; i++) {
      const check = await send("Runtime.evaluate", {
        expression: "Boolean(window.__diagramReady && typeof window.__renderFrame === 'function')",
        returnByValue: true
      });
      if (check.result?.value === true) break;
      await new Promise((r) => setTimeout(r, 150));
    }

    console.log(`Capturing ${TOTAL_FRAMES} frames at ${WIDTH}x${HEIGHT} (${FPS} fps)...`);
    for (let frame = 0; frame < TOTAL_FRAMES; frame++) {
      const t = (frame / FPS).toFixed(4);
      await send("Runtime.evaluate", {
        expression: `window.__renderFrame(${t})`
      });
      const { data } = await send("Page.captureScreenshot", { format: "png" });
      const file = path.join(framesDir, `frame_${String(frame).padStart(4, "0")}.png`);
      fs.writeFileSync(file, Buffer.from(data, "base64"));
    }

    // Also save a static snapshot at t = 5.1s (all verdicts highlighted)
    fs.copyFileSync(
      path.join(framesDir, `frame_${String(Math.round(5.1 * FPS)).padStart(4, "0")}.png`),
      path.join(__dirname, "architecture-diagram.png")
    );

    ws.close();

    const palettePath = path.join(framesDir, "palette.png");
    const gifOut = path.join(__dirname, "architecture-flow.gif");

    console.log("Generating optimized GIF palette with ffmpeg...");
    execFileSync(
      "ffmpeg",
      [
        "-y",
        "-framerate", String(FPS),
        "-i", path.join(framesDir, "frame_%04d.png"),
        "-vf", `fps=${FPS},scale=${WIDTH}:-1:flags=lanczos,palettegen=max_colors=192:stats_mode=diff`,
        palettePath
      ],
      { stdio: "inherit" }
    );

    console.log("Compiling final GIF...");
    execFileSync(
      "ffmpeg",
      [
        "-y",
        "-framerate", String(FPS),
        "-i", path.join(framesDir, "frame_%04d.png"),
        "-i", palettePath,
        "-lavfi", `fps=${FPS},scale=${WIDTH}:-1:flags=lanczos [x]; [x][1:v] paletteuse=dither=sierra2_4a`,
        "-loop", "0",
        gifOut
      ],
      { stdio: "inherit" }
    );

    const sizeKB = (fs.statSync(gifOut).size / 1024).toFixed(1);
    console.log(`Done! Generated ${gifOut} (${sizeKB} KB) and static PNG.`);
  } finally {
    chrome.kill("SIGKILL");
    server.close();
    fs.rmSync(framesDir, { recursive: true, force: true });
    fs.rmSync(chromeProfile, { recursive: true, force: true });
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
