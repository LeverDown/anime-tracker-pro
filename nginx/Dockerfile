FROM nginx:1.27-alpine

RUN apk add --no-cache openssl

COPY default.conf /etc/nginx/conf.d/default.conf
COPY 10-tls-cert.sh /docker-entrypoint.d/10-tls-cert.sh
RUN sed -i 's/\r$//' /docker-entrypoint.d/10-tls-cert.sh && chmod +x /docker-entrypoint.d/10-tls-cert.sh

EXPOSE 80 443
