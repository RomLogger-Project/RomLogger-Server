# Lab-only mock OpenID Provider (oidc-provider-mock, MIT) for the isolated W6 Lab.
# Never used in production. Users are chosen per authorization request (form field "sub").
FROM python:3.13-slim
RUN --mount=type=secret,id=extra_ca,required=false \
    if [ -f /run/secrets/extra_ca ]; then export PIP_CERT=/run/secrets/extra_ca; fi; \
    pip install --no-cache-dir oidc-provider-mock==0.4.8 && useradd --system --uid 10002 idp
USER 10002
# Bound to 127.0.0.1 inside the web container's network namespace (network_mode service:web).
CMD ["python", "-m", "oidc_provider_mock", "-H", "127.0.0.1", "-p", "29400", "-n", "true"]
