# SP4 all-in-one image UNDER TEST, configured as a SAML SP for the e2e login.
# BASE_IMAGE lets CI point this at the freshly-built local image.
ARG BASE_IMAGE=i2incommon/shibboleth_sp:4.0.0beta1_12072026_rocky10_multiarch
FROM ${BASE_IMAGE}

# --- Hub (SAML SP) config ---
# SP identity + which IdP to use; accept attributes for the test; reuse the
# legacy test SP's keypair (matches the cert already in the IdP's testsp-metadata);
# trust the test IdP's metadata.
COPY container_files/conf/sp/sp.properties       /opt/shibboleth-idp/conf/sp/sp.properties
COPY container_files/conf/sp/saml.properties     /opt/shibboleth-idp/conf/sp/saml.properties
# Hub-side inbound attribute filter: the stock example filter drops `mail`
# (its only mail rule is gated on a metadata tag our IdP doesn't advertise),
# so supply one that permits the attributes this SP consumes.
COPY container_files/conf/attribute-filter.xml   /opt/shibboleth-idp/conf/attribute-filter.xml
COPY container_files/conf/metadata-providers.xml /opt/shibboleth-idp/conf/metadata-providers.xml
COPY container_files/metadata/idp-metadata.xml   /opt/shibboleth-idp/metadata/idp-metadata.xml
COPY container_files/credentials/sp/             /opt/shibboleth-idp/credentials/sp/

# --- Agent side ---
# Protect /secure and run a CGI there that dumps the released attributes.
COPY container_files/httpd/shib4-protect.conf    /etc/httpd/conf.d/shib4-protect.conf
COPY container_files/secure/index.cgi            /var/www/html/secure/index.cgi
RUN mkdir -p /var/www/html/secure && chmod +x /var/www/html/secure/index.cgi

# ServerName (with the published :8443 port so the Agent's ACS URL matches the
# metadata) is supplied via the SERVER_NAME env var in docker-compose.yml.

EXPOSE 443
