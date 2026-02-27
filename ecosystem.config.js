const crypto = require("crypto");

// Generate a stable NEXTAUTH_SECRET if not provided via environment.
// Falls back to a deterministic key derived from the machine hostname so
// restarts don't invalidate existing sessions.
const nextauthSecret =
  process.env.NEXTAUTH_SECRET ||
  crypto.createHash("sha256").update("neura-" + require("os").hostname()).digest("hex");

module.exports = {
  apps: [
    {
      name: "neura-frontend",
      script: "npm",
      args: "start",
      cwd: __dirname + "/frontend",
      instances: 1,
      autorestart: true,
      max_restarts: 10,
      restart_delay: 5000,
      watch: false,
      merge_logs: true,
      out_file: "./logs/neura-frontend-out.log",
      error_file: "./logs/neura-frontend-error.log",
      env: {
        NODE_ENV: "production",
        PORT: "7891",
        BACKEND_URL: "http://127.0.0.1:7892",
        NEXTAUTH_SECRET: nextauthSecret,
        NEXTAUTH_URL: process.env.NEXTAUTH_URL || "https://neura.abhirupghosh.com",
        API_AUTH_TOKEN: process.env.API_AUTH_TOKEN,
      },
    },
    {
      name: "neura-api",
      script: "uv",
      args: "run uvicorn neura.main:app --host 127.0.0.1 --port 7892",
      cwd: __dirname,
      instances: 1,
      autorestart: true,
      max_restarts: 10,
      restart_delay: 5000,
      watch: false,
      merge_logs: true,
      out_file: "./logs/neura-api-out.log",
      error_file: "./logs/neura-api-error.log",
      env: {
        NODE_ENV: "production",
        LOG_LEVEL: "INFO",
        CLAUDECODE: "",
      },
    },
    {
      name: "neura-worker",
      script: "uv",
      args: "run python -m neura.queue.run_worker",
      cwd: __dirname,
      instances: 1,
      autorestart: true,
      max_restarts: 10,
      restart_delay: 5000,
      watch: false,
      merge_logs: true,
      out_file: "./logs/neura-worker-out.log",
      error_file: "./logs/neura-worker-error.log",
      env: {
        NODE_ENV: "production",
        LOG_LEVEL: "INFO",
        CLAUDECODE: "",
      },
    },
  ],
};
