# docker-images/verilog.Dockerfile
FROM debian:stable-slim

# iverilog package includes the `vvp` runtime (no separate package)
RUN apt-get update && apt-get install -y --no-install-recommends \
      iverilog ca-certificates tini \
    && rm -rf /var/lib/apt/lists/*

# Run as non-root
RUN useradd -ms /bin/bash runner
USER runner
WORKDIR /workspace

ENTRYPOINT ["/usr/bin/tini","--"]
CMD ["bash","-lc","sleep infinity"]