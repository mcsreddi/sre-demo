FROM python:3.11-slim
WORKDIR /opt
COPY agent/requirements.txt agent/requirements.txt
RUN pip install --no-cache-dir -r agent/requirements.txt
COPY agent/ agent/
COPY runbooks/ runbooks/
ENV PORT=8090
EXPOSE 8090
CMD ["python", "-m", "agent", "--serve"]
