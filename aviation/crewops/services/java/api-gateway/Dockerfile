# Author: Animesh Kumar Dubey
# Build from services/java (the build needs the parent pom and every module's pom):
#   docker build -f api-gateway/Dockerfile -t crewops/api-gateway .

# ---- build stage ----------------------------------------------------------------------------
FROM maven:3.9-eclipse-temurin-25 AS build
WORKDIR /src
COPY pom.xml ./
COPY crewops-common/pom.xml crewops-common/
COPY roster-service/pom.xml roster-service/
COPY crew-ops-api/pom.xml crew-ops-api/
COPY notification-service/pom.xml notification-service/
COPY api-gateway/pom.xml api-gateway/
# Resolve dependencies in their own layer so code changes do not re-download them.
RUN mvn -B -q -pl api-gateway -am dependency:go-offline -Djacoco.skip=true || true
# The gateway's tests compile against crewops-common's test-jar (FailureLab), so -am builds that module
# from its sources too; -DskipTests still compiles the tests, it only does not run them.
COPY crewops-common/src crewops-common/src
COPY api-gateway/src api-gateway/src
# Maven Central sometimes answers "too many requests". What was fetched so far is kept between the tries.
RUN for wait in 15 45 0; do mvn -B -q -pl api-gateway -am package -DskipTests -Djacoco.skip=true && break; sleep $wait; done \
 && cp api-gateway/target/api-gateway-*.jar /src/app.jar \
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
    PORT=8080
EXPOSE 8080
# Kubernetes probes: /actuator/health/liveness and /actuator/health/readiness (no token needed)
ENTRYPOINT ["java", "org.springframework.boot.loader.launch.JarLauncher"]
