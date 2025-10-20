FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive
ENV TZ=Asia/Seoul

RUN apt update && apt-get install -y curl apt-utils ca-certificates gnupg software-properties-common

RUN add-apt-repository ppa:deadsnakes/ppa && \
    apt-get update && \
    apt install -y python3.11

RUN apt install -y python3.11-venv python3.11-distutils python3.11-dev build-essential libffi-dev && \
    curl -sS https://bootstrap.pypa.io/get-pip.py | python3.11

RUN update-alternatives --install /usr/bin/python python /usr/bin/python3.11 1 \
    && update-alternatives --install /usr/bin/pip pip /usr/local/bin/pip3.11 1

RUN curl -fsSL https://deb.nodesource.com/setup_20.x | bash - && \
    apt-get install -y nodejs && \
    npm install -g npm@latest

RUN python3.11 -m pip install --upgrade pip setuptools wheel
RUN python3.11 -m pip install cffi

COPY ./requirements.txt /tmp/requirements.txt
RUN python3.11 -m pip install -r /tmp/requirements.txt

WORKDIR /app

CMD ["bash"]