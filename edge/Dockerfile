# The production Worker, Queue and Durable Object in Cloudflare's local runtime.
FROM node:22-slim
RUN npm install --global wrangler@4.177.0
WORKDIR /app
RUN mkdir /state && chown node:node /app /state
USER node
COPY hosted.mjs worker.mjs render.jsonc ./
ENV CI=true WRANGLER_SEND_METRICS=false CLOUDFLARE_INCLUDE_PROCESS_ENV=true
EXPOSE 8787
CMD ["wrangler", "dev", "--config", "render.jsonc", "--ip", "0.0.0.0", "--port", "8787", "--persist-to", "/state"]
