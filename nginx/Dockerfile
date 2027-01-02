# Stage 1: Build the React frontend
FROM node:24-alpine AS frontend-build
WORKDIR /frontend
COPY frontend/package*.json ./
RUN npm ci --prefer-offline
COPY frontend/ ./
RUN npm run build

# Stage 2: nginx serves the React SPA + proxies /api/ to Flask
FROM nginx:1.30-alpine

# Remove default config
RUN rm -f /etc/nginx/conf.d/default.conf

# Copy built React app
COPY --from=frontend-build /frontend/dist /usr/share/nginx/html

# Copy nginx config and error page
COPY nginx/nginx.conf /etc/nginx/conf.d/default.conf
COPY nginx/502.html /usr/share/nginx/html/502.html

RUN mkdir -p /etc/nginx/ssl /var/cache/nginx/radar

EXPOSE 80 443
CMD ["nginx", "-g", "daemon off;"]
