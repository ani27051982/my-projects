# Author: Animesh Kumar Dubey
FROM maven:3.9.9-eclipse-temurin-21 AS build
WORKDIR /workspace
COPY pom.xml ./pom.xml
COPY src ./src
# Maven Central sometimes answers "too many requests". What was fetched so far is kept between the tries.
RUN for wait in 15 45 0; do \
      mvn --batch-mode --no-transfer-progress -DskipTests package && exit 0; sleep $wait; \
    done; exit 1

FROM eclipse-temurin:21-jre
# The base image is rebuilt less often than Ubuntu fixes its packages. pebble is an unused tool in it.
RUN apt-get update && apt-get upgrade -y && rm -rf /var/lib/apt/lists/* /usr/bin/pebble
WORKDIR /app
RUN useradd --system --uid 10001 appuser
COPY --from=build /workspace/target/commerce-gateway-0.1.0.jar /app/app.jar
USER 10001
EXPOSE 8088 9080
ENTRYPOINT ["java", "-XX:MaxRAMPercentage=75", "-jar", "/app/app.jar"]
