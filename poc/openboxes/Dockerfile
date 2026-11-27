# Same as upstream docker/Dockerfile (openboxes/openboxes), for arm64, running the release WAR with the
# K Garden patches (build-war.sh -> openboxes-kgarden.war; patches/ holds the source changes).
FROM eclipse-temurin:8-jre-jammy
EXPOSE 8080
RUN apt-get update && apt-get install -y --no-install-recommends curl && rm -rf /var/lib/apt/lists/*
RUN useradd --user-group --shell /bin/false --home-dir /app openboxes
WORKDIR /app
RUN mkdir uploads && chown openboxes:openboxes uploads
COPY --chown=openboxes:openboxes openboxes-kgarden.war openboxes.war
USER openboxes
HEALTHCHECK --interval=30s --timeout=5s --start-period=180s CMD curl -fsS localhost:8080/openboxes/health | grep -q UP || exit 1
CMD ["java", "-Dgrails.env=prod", "-jar", "/app/openboxes.war"]
