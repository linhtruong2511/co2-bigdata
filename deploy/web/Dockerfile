# Giao diện (web/): build bằng Node rồi phục vụ bằng nginx; nginx proxy /api/ -> dịch vụ `api`
# nên trình duyệt chỉ thấy một origin (không cần CORS).
# Build tay từ gốc repo:  docker build -f deploy/web/Dockerfile -t co2-web:local .
FROM node:22-alpine AS build
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

FROM nginx:1.27-alpine
COPY deploy/web/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /web/dist /usr/share/nginx/html
EXPOSE 80
