FROM node:20-slim AS build

WORKDIR /app

COPY package.json yarn.lock* ./
RUN npm install --legacy-peer-deps && \
    npm install ajv ajv-keywords --legacy-peer-deps

COPY . .
ARG REACT_APP_BACKEND_URL
ENV REACT_APP_BACKEND_URL=$REACT_APP_BACKEND_URL

ENV CI=false

RUN npm run build

FROM nginx:stable-alpine
COPY --from=build /app/build /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf
EXPOSE 80
CMD ["nginx", "-g", "daemon off;"]
