.PHONY: build-ScannerFunction build-TraderFunction build-SLTrackerFunction build-TelegramBotFunction build-DailyReportFunction build-KiteProxyFunction

# Shared build logic — installs kiteconnect without pywin32, then all other deps
# boto3/botocore: excluded — pre-installed in Lambda Python 3.12 runtime
# Twisted/autobahn: excluded — only for Kite WebSocket (not used)
# pandas_ta installed with --no-deps to avoid numba+llvmlite (~200MB unzipped)
#   pandas_ta core indicators work fine without numba (numba only adds JIT speed)
define build_function
	pip install --target "$(1)" --no-deps kiteconnect==5.0.1
	powershell -Command "$$f='$(1)\kiteconnect\__init__.py'; (Get-Content $$f) | Where-Object { $$_ -notmatch 'KiteTicker' } | Set-Content $$f"
	pip install --target "$(1)" --no-deps "pandas_ta==0.4.71b0"
	pip install --target "$(1)" --upgrade --no-cache-dir \
		six \
		"requests>=2.31.0" \
		"pyOpenSSL<26.1" \
		service-identity \
		python-dateutil \
		tqdm
	pip install --target "$(1)" \
		--platform manylinux2014_x86_64 \
		--python-version 3.12 \
		--implementation cp \
		--only-binary=:all: \
		numpy \
		"pandas>=2.3.2"
	powershell -Command "$$nf='$(1)\numpy\__init__.py'; if (Test-Path $$nf) { $$c=(Get-Content $$nf -Raw); $$c=$$c -replace '(?ms)# start delvewheel patch.*?# end delvewheel patch\r?\n', ''; Set-Content $$nf $$c }"
	powershell -Command "$$pf='$(1)\pandas\__init__.py'; if (Test-Path $$pf) { $$c=(Get-Content $$pf -Raw); $$c=$$c -replace '(?ms)# start delvewheel patch.*?# end delvewheel patch\r?\n', ''; Set-Content $$pf $$c }"
	xcopy /E /I /Y "lambda" "$(1)\lambda"
	xcopy /E /I /Y "shared" "$(1)\shared"
	xcopy /E /I /Y "config" "$(1)\config"
	powershell -Command "Get-ChildItem -Path '$(1)' -Recurse -Directory -Filter '__pycache__' | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue"
	powershell -Command "Get-ChildItem -Path '$(1)' -Recurse -Directory -Filter 'tests' | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue"
endef

build-ScannerFunction:
	$(call build_function,$(ARTIFACTS_DIR))

build-TraderFunction:
	$(call build_function,$(ARTIFACTS_DIR))

build-SLTrackerFunction:
	$(call build_function,$(ARTIFACTS_DIR))

build-TelegramBotFunction:
	$(call build_function,$(ARTIFACTS_DIR))

build-DailyReportFunction:
	$(call build_function,$(ARTIFACTS_DIR))

build-KiteProxyFunction:
	$(call build_function,$(ARTIFACTS_DIR))
