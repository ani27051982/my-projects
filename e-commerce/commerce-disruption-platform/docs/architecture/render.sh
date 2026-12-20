#!/usr/bin/env bash
# Author: Animesh Kumar Dubey
# Re-render every diagram in this folder from its PlantUML source.
# Needs Java 17+; downloads the PlantUML jar from Maven Central on first use.
set -euo pipefail
cd "$(dirname "$0")"
VERSION=1.2025.10
JAR="${PLANTUML_JAR:-$HOME/.cache/plantuml-$VERSION.jar}"
if [ ! -f "$JAR" ]; then
  mkdir -p "$(dirname "$JAR")"
  curl -fsSL -o "$JAR" "https://repo1.maven.org/maven2/net/sourceforge/plantuml/plantuml/$VERSION/plantuml-$VERSION.jar"
fi
java -jar "$JAR" -tpng hld.puml lld-*.puml
