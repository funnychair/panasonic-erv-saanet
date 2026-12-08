.PHONY: test run install-service uninstall-service

test:
	python3 -m unittest discover -s tests -v

run:
	python3 -m erv_saanet

install-service:
	mkdir -p $(HOME)/.config/systemd/user
	cp systemd/erv-saanet.service $(HOME)/.config/systemd/user/erv-saanet.service
	systemctl --user daemon-reload
	systemctl --user enable --now erv-saanet.service
	systemctl --user status erv-saanet.service --no-pager || true

uninstall-service:
	systemctl --user disable --now erv-saanet.service || true
	rm -f $(HOME)/.config/systemd/user/erv-saanet.service
	systemctl --user daemon-reload
