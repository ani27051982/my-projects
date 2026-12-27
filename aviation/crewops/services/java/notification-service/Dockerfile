# Author: Animesh Kumar Dubey
# Build from services/java (the build needs the parent pom and crewops-common):
#   docker build -f notification-service/Dockerfile -t crewops/notification-service .

# ---- build stage ----------------------------------------------------------------------------
FROM maven:3.9-eclipse-temurin-25 AS build
# aws adds the sign-in to Amazon MSK (the only optional profile); empty for every other Kafka.
ARG MAVEN_PROFILES=""
WORKDIR /src
COPY pom.xml ./
COPY crewops-common/pom.xml crewops-common/
COPY roster-service/pom.xml roster-service/
COPY crew-ops-api/pom.xml crew-ops-api/
COPY notification-service/pom.xml notification-service/
COPY api-gateway/pom.xml api-gateway/
# Resolve dependencies in their own layer so code changes do not re-download them.
RUN mvn -B -q ${MAVEN_PROFILES:+-P$MAVEN_PROFILES} -pl notification-service -am dependency:go-offline -Djacoco.skip=true || true
COPY crewops-common/src crewops-common/src
COPY notification-service/src notification-service/src
# Maven Central sometimes answers "too many requests". What was fetched so far is kept between the tries.
RUN for wait in 15 45 0; do mvn -B -q ${MAVEN_PROFILES:+-P$MAVEN_PROFILES} -pl notification-service -am package -DskipTests -Djacoco.skip=true && break; sleep $wait; done \
 && cp notification-service/target/notification-service-*.jar /src/app.jar \
 && java -Djarmode=tools -jar /src/app.jar extract --layers --launcher --destination /layers

# ---- runtime stage --------------------------------------------------------------------------
FROM eclipse-temurin:25-jre
# Ubuntu's security updates published since the base image was built, and no /usr/bin/pebble: Ubuntu's service
# manager ships in the base image outside any package (so apt never updates its Go runtime), and nothing here runs it.
RUN apt-get update \
 && apt-get upgrade -y --no-install-recommends \
 && rm -rf /var/lib/apt/lists/* /usr/bin/pebble \
 && groupadd --system --gid 10001 crewops \
 && useradd --system --uid 10001 --gid crewops --home-dir /app --shell /usr/sbin/nologin crewops
WORKDIR /app
# Spring Boot layers, least to most frequently changed.
COPY --from=build --chown=10001:10001 /layers/dependencies/ ./
COPY --from=build --chown=10001:10001 /layers/spring-boot-loader/ ./
COPY --from=build --chown=10001:10001 /layers/snapshot-dependencies/ ./
COPY --from=build --chown=10001:10001 /layers/application/ ./
USER 10001:10001
ENV JAVA_TOOL_OPTIONS="-XX:MaxRAMPercentage=75 -XX:+ExitOnOutOfMemoryError" \
    PORT=8083
EXPOSE 8083
# Kubernetes probes: /actuator/health/liveness and /actuator/health/readiness
ENTRYPOINT ["java", "org.springframework.boot.loader.launch.JarLauncher"]
