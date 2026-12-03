FROM quay.io/centos/centos:stream9
LABEL description="Run Kuadrant integration tests \
Default ENTRYPOINT: 'make' and CMD: 'test' \
Bind dynaconf settings to /opt/secrets.yaml \
Bind kubeconfig to /opt/kubeconfig \
Bind a dir to /test-run-results to get reports "

RUN useradd --no-log-init -u 1001 -g root -m testsuite
RUN dnf install -y python3.11 python3.11-pip make git && dnf clean all

RUN curl -LO "https://dl.k8s.io/release/v1.30.2/bin/linux/amd64/kubectl" && \
    mv kubectl /usr/local/bin &&\
    chmod +x /usr/local/bin/kubectl

RUN curl -L https://github.com/cloudflare/cfssl/releases/download/v1.6.4/cfssl_1.6.4_linux_amd64 >/usr/bin/cfssl && \
    chmod +x /usr/bin/cfssl

RUN curl -sL https://github.com/kube-burner/kube-burner/releases/download/v1.16.4/kube-burner-V1.16.4-linux-x86_64.tar.gz |\
    tar -xz -C /usr/bin --wildcards 'kube-burner' && chmod 0755 /usr/bin/kube-burner

RUN TAG=$(curl -sI https://github.com/Kuadrant/dns-operator/releases/latest | grep -i ^location: | sed 's|.*/||' | tr -d '\r') && \
    curl -sL "https://github.com/Kuadrant/dns-operator/releases/download/${TAG}/kubectl-kuadrant_dns-${TAG}-linux-amd64.tar.gz" | \
    tar -xz -C /usr/local/bin kubectl-kuadrant_dns && chmod +x /usr/local/bin/kubectl-kuadrant_dns

RUN python3.11 -m pip --no-cache-dir install poetry

WORKDIR /opt/workdir/kuadrant-testsuite

COPY . .

RUN mkdir -m 0770 /test-run-results && mkdir -m 0750 /opt/workdir/virtualenvs && chown testsuite /test-run-results && \
    chown testsuite -R /opt/workdir/*

RUN touch /run/kubeconfig && chmod 660 /run/kubeconfig && chown testsuite /run/kubeconfig

USER testsuite


ENV KUBECONFIG=/run/kubeconfig \
    SECRETS_FOR_DYNACONF=/run/secrets.yaml \
    POETRY_VIRTUALENVS_PATH=/opt/workdir/virtualenvs/ \
    SSL_CERT_FILE=/etc/pki/tls/certs/ca-bundle.crt \
    junit=yes \
    resultsdir=/test-run-results

RUN make poetry-no-dev && \
	chmod -R u+w $HOME/.cache && \
	rm -Rf $HOME/.cache/*

ENTRYPOINT [ "make" ]
CMD [ "test" ]
