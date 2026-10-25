FROM oven/bun:1.4.4-slim

WORKDIR /app

COPY package.json bun.lock ./
RUN bun install --frozen-lockfile

COPY src/ src/

EXPOSE 4000

CMD ["bun", "run", "src/index.ts"]
