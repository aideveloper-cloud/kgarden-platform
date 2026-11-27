# Same as upstream docker/Dockerfile (openboxes/openboxes), built for arm64 from the release WAR.
FROM eclipse-temurin:8-jre-jammy
ARG OPENBOXES_VERSION
EXPOSE 8080
RUN apt-get update && apt-get install -y --no-install-recommends curl && rm -rf /var/lib/apt/lists/*
RUN useradd --user-group --shell /bin/false --home-dir /app openboxes
WORKDIR /app
RUN mkdir uploads && chown openboxes:openboxes uploads \
 && curl -fsSL -o openboxes.war "https://github.com/openboxes/openboxes/releases/download/${OPENBOXES_VERSION}/openboxes.war" \
 && chown openboxes:openboxes openboxes.war
USER openboxes
HEALTHCHECK --interval=30s --timeout=5s --start-period=180s CMD curl -fsS localhost:8080/openboxes/health | grep -q UP || exit 1
CMD ["java", "-Dgrails.env=prod", "-jar", "/app/openboxes.war"]
