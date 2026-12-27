FROM eclipse-temurin:21-jre-alpine@sha256:5d7689f47d670aca766b9503a70bccc2d73b4eb9221ae8f714ae958313c4ce70
RUN apk upgrade --no-cache
WORKDIR /app
COPY target/merchant-demo.jar merchant.jar
USER 10001:10001
EXPOSE 9000
HEALTHCHECK --interval=3s --timeout=2s --start-period=10s CMD wget -qO- http://127.0.0.1:9000/orders || exit 1
ENTRYPOINT ["java","-jar","merchant.jar"]
