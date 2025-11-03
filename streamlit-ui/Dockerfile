FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    STREAMLIT_SERVER_PORT=6002 \
    STREAMLIT_SERVER_ADDRESS=0.0.0.0 \
    STREAMLIT_BROWSER_GATHERUSAGESTATS=false

WORKDIR /app

RUN pip install --upgrade pip

COPY streamlit-ui/requirements.txt /tmp/requirements.txt
RUN pip install -r /tmp/requirements.txt

COPY streamlit_app.py /app/streamlit_app.py

EXPOSE 6002

CMD ["streamlit", "run", "streamlit_app.py"]
