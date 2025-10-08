# docker-images/systemverilog.Dockerfile
FROM debian:stable-slim

# Verilator plus toolchain; tini for clean signal handling
RUN apt-get update && apt-get install -y --no-install-recommends \
      verilator g++ make ca-certificates tini \
    && rm -rf /var/lib/apt/lists/*

RUN useradd -ms /bin/bash runner
USER runner
WORKDIR /workspace

ENTRYPOINT ["/usr/bin/tini","--"]
CMD ["bash","-lc","sleep infinity"]