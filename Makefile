.PHONY: install run dashboard jarvis test lint clean

install:
	pip install -r requirements.txt

run:
	python scheduler.py

dashboard:
	python dashboard/app.py

test:
	pytest tests/ -v

clean:
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	find . -name "*.pyc" -delete 2>/dev/null || true
	rm -f wheelhouse.log wheelhouse.log.*
