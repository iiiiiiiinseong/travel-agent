FROM nvidia/cuda:12.1.0-cudnn8-devel-ubuntu20.04

ENV DEBIAN_FRONTEND=noninteractive
ENV TZ=Asia/Seoul

# 기본 패키지 설치 + deadsnakes PPA 준비
RUN apt-get update && apt-get install -y \
    software-properties-common \
    curl

# deadsnakes PPA 추가 (Python 3.11 설치용)
RUN add-apt-repository ppa:deadsnakes/ppa -y && apt-get update

# Python 3.11 + pip 설치
RUN apt-get install -y python3.11 python3.11-distutils python3.11-venv \
    && curl -sS https://bootstrap.pypa.io/get-pip.py | python3.11

# 기본 python, pip 명령어를 3.11로 연결
RUN update-alternatives --install /usr/bin/python python /usr/bin/python3.11 1 \
    && update-alternatives --install /usr/bin/pip pip /usr/local/bin/pip3.11 1

# PyTorch (CUDA 12.6 지원 빌드) 설치
RUN pip install --upgrade pip \
    && pip install torch==2.5.1 torchvision==0.20.1 torchaudio==2.5.1 --index-url https://download.pytorch.org/whl/cu121

# base 이미지의 기본 로직이 시작하자마자 설정된 entrypoint로 접속함 -> /opt/nvidia/nvidia_entrypoint.sh
# WSL2 + Windows 환경에서는 이 스크립트가 실행할 수 없는 형식으로 빌드됨
# 또한 --gpus all 옵션과 ENTRYPOINT 충돌
# NVIDIA Container Toolkit은 기본 엔트리포인트에서 GPU를 초기화하도록 설계됨
# 그러나 Windows + WSL2 환경에서는 스크립트 자체가 bash/x86_64 실행 포맷과 호환되지 않음
# 하여 entrypoint를 재정의 하여 비워줌
ENTRYPOINT []
CMD ["bash"]