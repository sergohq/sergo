# Set SERGO_BASE_PATH only to serve under a sub-path (for example /sergo-app/, with the trailing
# slash). It is a build argument because the built pages carry it in every URL they request.
ARG SERGO_BASE_PATH=/

FROM node:24-alpine AS build
ARG SERGO_BASE_PATH
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

FROM nginx:1.30-alpine
ARG SERGO_BASE_PATH
COPY nginx.conf /tmp/nginx.conf
# Substitute only the named variable, so nginx variables such as $host and $uri stay as they are.
RUN envsubst '$SERGO_BASE_PATH' < /tmp/nginx.conf > /etc/nginx/conf.d/default.conf && rm /tmp/nginx.conf
# Remove the image's default welcome page. With a sub-path build it would stay visible at the root.
RUN rm -rf /usr/share/nginx/html/*
COPY --from=build /app/dist /usr/share/nginx/html${SERGO_BASE_PATH}
