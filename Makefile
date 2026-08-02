.PHONY: build-KiteLoginFunction build-ScannerFunction build-TraderFunction build-SLTrackerFunction build-TelegramBotFunction build-DailyReportFunction build-KiteProxyFunction

build-KiteLoginFunction:
	python3 ../scripts/build_lambda.py

build-ScannerFunction:
	python3 ../scripts/build_lambda.py

build-TraderFunction:
	python3 ../scripts/build_lambda.py

build-SLTrackerFunction:
	python3 ../scripts/build_lambda.py

build-TelegramBotFunction:
	python3 ../scripts/build_lambda.py

build-DailyReportFunction:
	python3 ../scripts/build_lambda.py

build-KiteProxyFunction:
	python3 ../scripts/build_lambda.py

