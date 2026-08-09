from rq import Worker

from app.worker.queue import ingest_queue, redis_conn

if __name__ == "__main__":
    Worker([ingest_queue], connection=redis_conn).work()
