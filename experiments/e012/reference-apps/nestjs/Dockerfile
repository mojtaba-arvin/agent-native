ARG BASE_IMAGE
FROM --platform=linux/amd64 ${BASE_IMAGE} AS build

WORKDIR /app
COPY nestjs/package.json nestjs/package-lock.json ./
RUN npm ci
COPY nestjs/ /app/
COPY schema/ /app/schema/
RUN npm run build

FROM --platform=linux/amd64 ${BASE_IMAGE} AS runtime
ENV NODE_ENV=production PORT=8000
WORKDIR /app
COPY nestjs/package.json nestjs/package-lock.json ./
RUN npm ci --omit=dev
COPY --from=build /app/dist/ /app/dist/
COPY schema/ /app/schema/

EXPOSE 8000
CMD ["node", "dist/main.js"]
