ARG BUILD_FROM
FROM $BUILD_FROM
ARG BUILD_VERSION
ENV NT1100_VERSION=$BUILD_VERSION
# upgrade: obraz bazowy bywa starszy niż poprawki bezpieczeństwa Alpine (N-09)
RUN apk upgrade --no-cache && apk add --no-cache python3 openssl && (apk add --no-cache py3-paho-mqtt || echo "MQTT library not available")
COPY server.py tozsamosc.py nav.py ntt.py graf.py adresy.py navapi.py traffic_budget.py demo-trasa.json route_integrity.py route_inventory.py route_v2.py route_v2_http.py route_v2_integration.py route_v2_features.py route_saved.py legacy_ride_sessions.py /app/
COPY www /app/www
COPY firmware /app/firmware
CMD ["python3", "-u", "/app/server.py"]
