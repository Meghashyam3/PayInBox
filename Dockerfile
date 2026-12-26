FROM eclipse-temurin:21-jre-alpine@sha256:5d7689f47d670aca766b9503a70bccc2d73b4eb9221ae8f714ae958313c4ce70
RUN apk upgrade --no-cache && mkdir -p /shared/worker && chown 10001:10001 /shared/worker
WORKDIR /app
COPY target/payinbox-0.7.0.jar app.jar
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --start-period=15s CMD wget -q -O /dev/null http://127.0.0.1:8000/health || exit 1
ENTRYPOINT ["java","-jar","app.jar"]
CMD ["serve"]


