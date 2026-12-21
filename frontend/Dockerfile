# Local development server only. Not a production image.
FROM node:24-alpine
RUN npm install --global pnpm@10.31.0
WORKDIR /app
COPY package.json pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY . .
EXPOSE 5173
CMD ["pnpm", "dev", "--host", "0.0.0.0"]
