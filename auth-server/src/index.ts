const port = Number(process.env.PORT) || 4000;

console.log("[auth] Starting server on port", port);

Bun.serve({
  port,
  fetch(request: Request): Response {
    const url = new URL(request.url);
    if (url.pathname === "/health") {
      return new Response(JSON.stringify({ status: "ok" }), {
        headers: { "Content-Type": "application/json" },
      });
    }
    return new Response("Neura Auth Server", { status: 200 });
  },
});

console.log("[auth] Server started");
