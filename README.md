# Решение проблемы с USB Wi-Fi 6 адаптерами MediaTek MT7921U (VID:PID 1111:1111) в Linux

Данное руководство объясняет, как заставить работать дешевые китайские USB Wi-Fi 6 / 6E адаптеры на базе чипа **MediaTek MT7921U (MT7921AU / AIC M7921)** в Linux, которые по умолчанию определяется как USB-флешка / виртуальный CD-диск (`VID:PID 1111:1111`) и не переключаются в режим беспроводной сетевой карты.

---

## 📌 Симптомы проблемы

При подключении Wi-Fi адаптера к ПК с Linux:

1. **Беспроводной сетевой интерфейс (`wlan0` / `wlx...`) НЕ появляется.**
2. В `lsusb` адаптер отображается как устройство хранилища с фиктивным VID/PID:
   ```text
   Bus 003 Device 022: ID 1111:1111 Pandora International Ltd. M7921
   ```
3. В системных логах `dmesg` устройство определяется как **USB Mass Storage** (виртуальный накопитель ~8 МБ с Windows-драйверами):
   ```text
   usb 3-2: New USB device found, idVendor=1111, idProduct=1111
   usb-storage 3-2:1.0: USB Mass Storage device detected
   scsi host7: usb-storage 3-2:1.0
   scsi 7:0:0:0: Direct-Access  LGX  WIFI6  2.30
   sd 7:0:0:0: [sdd] 16104 512-byte logical blocks: (8.25 MB/7.86 MiB)
   ```
4. В Windows при этом всё работает автоматически, так как комплектный сервис/драйвер (`AicWifiService.exe` / `Usb_Driver.dll`) посылает специальную vendor-specific SCSI команду для перевода адаптера в режим Wi-Fi. В Linux этой автоматики по умолчанию нет.

---

## 💻 На каких адаптерах это сработает

Данный фикс гарантированно работает для:

* **Чипсеты:** MediaTek MT7921U / MT7921AU / AIC M7921
* **Маркировка на корпусе / упаковке:** `LGX WIFI6`, `AIC M7921`, `M7921`, безымянные китайские USB 3.0 Wi-Fi 6 / 6E свистки с AliExpress/Ozon/Wildberries.
* **Начальный VID:PID (Mass Storage mode):** `1111:1111` *(Pandora International Ltd. M7921)*
* **Целевой VID:PID (Wi-Fi mode):** `0e8d:7961` *(MediaTek Inc. Wi-Fi 6/6E Wireless USB LAN Card)*

---

## 🛠 Причина проблемы и технические детали

Адаптер использует технологию **USB modeswitch** (эмуляция флешки с драйверами при первом включении). 

Путем анализа USB-трафика (USBPcap на Windows) было выведено, что переключение устройства триггерится **двумя последовательными vendor-specific SCSI CBW командами** (`opcode 0xFD`):

1. **Handshake (Запрос):**
   * **CDB:** `fd 00 00 00 00 00 00 00 00 00 00 00 00 00 00 f3`
   * **Направление:** `IN` (чтение 5 байт ответа, устройство возвращает ASCII строки `"M7921"`).
2. **Switch Command (Команда переключения):**
   * **CDB:** `fd 00 00 00 00 00 00 00 00 00 00 00 00 00 00 f2`
   * **Направление:** `OUT` (0 байт данных).
   * После получения этой команды контроллер устройства немедленно перезапускается и переподключается к шине USB с реальным `VID:PID 0e8d:7961`.

---

## 🚀 Решение для Linux

### Способ 1. Быстрое ручное переключение (`usb_modeswitch`)

Убедитесь, что утилита `usb_modeswitch` установлена:
```bash
sudo apt update && sudo apt install -y usb-modeswitch
```

Так как для переключения требуются **два пакета подряд**, выполните в терминале **две команды по очереди**:

```bash
# 1. Шаг 1 — Рукопожатие (Handshake)
sudo usb_modeswitch -v 0x1111 -p 0x1111 -M "555342431234567805000000800010fd0000000000000000000000000000f3"

# 2. Шаг 2 — Команда переключения режима (Switch Command)
sudo usb_modeswitch -v 0x1111 -p 0x1111 -M "555342439876543200000000000010fd0000000000000000000000000000f2"
```

*(Примечание: сообщение `Response reading failed (error -1)` на 2-м шаге абсолютно нормально — устройство мгновенно отключается от USB и переходит в WiFi режим).*

---

### Способ 2. Автоматическое переключение при подключении (udev) **[РЕКОМЕНДУЕТСЯ]**

Чтобы адаптер автоматически переключался в WiFi режим каждый раз при включении ПК или втыкании в USB-порт:

1. **Создайте файл конфигурации `usb_modeswitch`:**
   ```bash
   sudo tee /etc/usb_modeswitch.d/1111:1111 << 'EOF'
   DefaultVendor=0x1111
   DefaultProduct=0x1111
   TargetVendor=0x0e8d
   TargetProduct=0x7961
   StandardEject=0
   MessageContent="555342431234567805000000800010fd0000000000000000000000000000f3"
   MessageContent2="555342439876543200000000000010fd0000000000000000000000000000f2"
   NeedResponse=1
   WaitBefore=1
   EOF
   ```

2. **Создайте правило `udev`:**
   ```bash
   sudo tee /etc/udev/rules.d/40-mt7921u-modeswitch.rules << 'EOF'
   ACTION=="add", SUBSYSTEM=="usb", ATTR{idVendor}=="1111", ATTR{idProduct}=="1111", RUN+="/usr/sbin/usb_modeswitch -I -c /etc/usb_modeswitch.d/1111:1111"
   EOF
   ```

3. **Обновите правила `udev`:**
   ```bash
   sudo udevadm control --reload-rules && sudo udevadm trigger
   ```

Теперь при подключении устройство будет автоматически переводиться в режим Wi-Fi адаптера без вашего участия!

---

### Способ 3. Переключение через Python-скрипт (`pyusb`)

Если у вас нет `usb_modeswitch` или требуется программное управление:

1. Установите `pyusb`:
   ```bash
   pip install pyusb
   # или для системных пакетов:
   sudo apt install -y python3-usb
   ```
2. Создайте файл `modeswitch_mt7921u.py` и запустите его:
   ```bash
   sudo python3 modeswitch_mt7921u.py
   ```

---

### Способ 4. Альтернативный

[Клик](https://github.com/FireTIA/mt7921u-modeswitch-linux/issues/1)

---

## 🔍 Проверка успешности

После переключения проверим статус системы:

1. **Проверка в `lsusb`:**
   ```bash
   lsusb | grep -i "0e8d:7961"
   ```
   *Вывод должен быть таким:*
   `Bus 004 Device 003: ID 0e8d:7961 MediaTek Inc. Wireless_Device` (или `Wi-Fi 6/6E Wireless USB LAN Card`).

2. **Проверка драйвера ядра:**
   Модуль ядра **`mt7921u`** входит в состав ядра Linux, начиная с версии **5.18+**.
   ```bash
   sudo dmesg | grep -E "mt7921|0e8d"
   ```
   В логах должно появиться подтверждение загрузки драйвера `mt7921u` и инициализация прошивки.

3. **Проверка сетевого интерфейса:**
   ```bash
   ip link show | grep wl
   ```
   В списке интерфейсов должен появиться ваш Wi-Fi адаптер (например, `wlxxxxxxxxxxxxxx`).

---

## Благодарности:
Gemini 3.6 Flash(Antigravity), Claude Sonnet 5 Medium, Claude sonnet 4.6(Antigravity), Qwen 3.8-Max-Preview. И моему терпению, что я эту хуйню не выкинул в окно 🙄

## 📄 Лицензия

MIT / Public Domain. Свободно для распространения и использования.
