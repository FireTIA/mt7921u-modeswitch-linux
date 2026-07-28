#!/usr/bin/env python3
"""
modeswitch_mt7921u.py — Переключение MediaTek MT7921U/AIC M7921
из USB Storage режима (VID:1111 PID:1111) в USB WiFi режим (VID:0E8D PID:7961)

Найдено реверс-инжинирингом Windows USBPcap трафика.

Устройство: LGX WIFI6 / AIC M7921 (MT7921U)
  Storage mode:  VID=0x1111 PID=0x1111 (Pandora International Ltd.)
  WiFi mode:     VID=0x0E8D PID=0x7961 (MediaTek Inc.)

Метод: два vendor-specific SCSI CBW пакета через Bulk endpoint:
  1. CBW с opcode 0xFD, CDB[15]=0xF3 (IN, 5 bytes) — запрос
  2. CBW с opcode 0xFD, CDB[15]=0xF2 (OUT, 0 bytes) — команда switch

Использование:
  sudo python3 modeswitch_mt7921u.py

Зависимости:
  pip install pyusb
  # или: apt install python3-usb

Альтернативно через usb_modeswitch:
  sudo usb_modeswitch -v 0x1111 -p 0x1111 -M "55534243123456780500000080001000fd0000000000000000000000000000f3"
"""

import sys
import time
import struct
import argparse

try:
    import usb.core
    import usb.util
    import usb.backend.libusb1
except ImportError:
    print("ОШИБКА: Установите pyusb:")
    print("  pip install pyusb")
    print("  # или: sudo apt install python3-usb")
    sys.exit(1)

# VID:PID устройства в storage режиме
STORAGE_VID = 0x1111
STORAGE_PID = 0x1111

# VID:PID после переключения
WIFI_VID = 0x0E8D
WIFI_PID = 0x7961

# CBW структура (31 байт):
# dCBWSignature    [4] = 0x43425355 ("USBC")
# dCBWTag          [4] = случайное число
# dCBWDataTransferLength [4] = длина данных
# bmCBWFlags       [1] = 0x80 (IN) или 0x00 (OUT)
# bCBWLUN          [1] = LUN (обычно 0)
# bCBWCBLength     [1] = длина CDB (до 16)
# CBWCB            [16] = CDB команда

def make_cbw(tag, data_length, flags, lun, cdb):
    """Создаём Command Block Wrapper"""
    cdb_len = len(cdb)
    assert cdb_len <= 16
    cdb_padded = cdb + bytes(16 - cdb_len)
    cbw = struct.pack('<4sIIBBB',
        b'USBC',       # signature
        tag,           # tag
        data_length,   # transfer length
        flags,         # flags (0x80=IN, 0x00=OUT)
        lun & 0x0F,    # LUN
        cdb_len & 0x1F # CDB length
    ) + cdb_padded
    assert len(cbw) == 31
    return cbw

def find_bulk_endpoints(intf):
    """Находим Bulk IN и OUT эндпоинты"""
    ep_out = None
    ep_in = None
    for ep in intf:
        if usb.util.endpoint_type(ep.bmAttributes) == usb.util.ENDPOINT_TYPE_BULK:
            if usb.util.endpoint_direction(ep.bEndpointAddress) == usb.util.ENDPOINT_OUT:
                ep_out = ep
            else:
                ep_in = ep
    return ep_out, ep_in

def modeswitch():
    print(f"[*] Ищем устройство VID={STORAGE_VID:04X} PID={STORAGE_PID:04X} (Storage mode)...")

    dev = usb.core.find(idVendor=STORAGE_VID, idProduct=STORAGE_PID)
    if dev is None:
        # Проверим не уже ли переключено
        wifi_dev = usb.core.find(idVendor=WIFI_VID, idProduct=WIFI_PID)
        if wifi_dev is not None:
            print(f"[*] Устройство уже в WiFi режиме (VID={WIFI_VID:04X} PID={WIFI_PID:04X})")
            print(f"[*] Всё готово! Адаптер должен быть виден как сетевой интерфейс.")
            return True
        print(f"[!] Устройство не найдено. Убедитесь что адаптер подключён.")
        return False

    print(f"[+] Найдено устройство: bus={dev.bus} address={dev.address}")
    print(f"    Manufacturer: {dev.manufacturer if dev.manufacturer else 'N/A'}")
    print(f"    Product: {dev.product if dev.product else 'N/A'}")
    print(f"    Serial: {dev.serial_number if dev.serial_number else 'N/A'}")

    # Отключаем kernel driver если он есть
    if dev.is_kernel_driver_active(0):
        print(f"[*] Отключаем kernel driver (usb-storage)...")
        try:
            dev.detach_kernel_driver(0)
            print(f"[+] Kernel driver отключён")
        except usb.core.USBError as e:
            print(f"[!] Не удалось отключить kernel driver: {e}")
            print(f"[!] Попробуйте: sudo rmmod usb-storage")
            # Продолжаем всё равно

    # Устанавливаем конфигурацию
    try:
        dev.set_configuration()
    except usb.core.USBError as e:
        print(f"[!] set_configuration error: {e} (игнорируем)")

    # Получаем интерфейс
    cfg = dev.get_active_configuration()
    intf = cfg[(0, 0)]
    
    # Claim interface
    try:
        usb.util.claim_interface(dev, intf.bInterfaceNumber)
    except usb.core.USBError as e:
        print(f"[!] claim_interface: {e}")

    # Находим endpoints
    ep_out, ep_in = find_bulk_endpoints(intf)
    if ep_out is None:
        print(f"[!] Не найден Bulk OUT endpoint!")
        return False
    print(f"[+] Bulk OUT EP: 0x{ep_out.bEndpointAddress:02X}")
    if ep_in:
        print(f"[+] Bulk IN  EP: 0x{ep_in.bEndpointAddress:02X}")

    tag_counter = [0x12345678]

    def next_tag():
        tag_counter[0] += 1
        return tag_counter[0]

    print()
    print("[*] Отправляем magic packets для переключения режима...")
    print()

    # =====================================================================
    # MAGIC PACKET 1: VENDOR SCSI 0xFD с CDB[15]=0xF3 (IN, запрашиваем 5 байт)
    # =====================================================================
    cdb1 = bytes([0xFD, 0x00, 0x00, 0x00, 0x00, 0x00,
                  0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
                  0x00, 0x00, 0x00, 0xF3])
    tag1 = next_tag()
    cbw1 = make_cbw(tag1, 5, 0x80, 0, cdb1)  # IN, 5 bytes

    print(f"[*] Magic Packet 1 (VENDOR 0xFD, CDB[15]=0xF3, IN, 5 bytes):")
    print(f"    CBW: {cbw1.hex()}")
    print(f"    CDB: {cdb1.hex()}")

    try:
        written = dev.write(ep_out.bEndpointAddress, cbw1, timeout=5000)
        print(f"[+] CBW1 отправлен ({written} bytes)")
    except usb.core.USBError as e:
        print(f"[!] Ошибка отправки CBW1: {e}")
        # Продолжаем

    # Читаем данные (5 байт)
    if ep_in:
        try:
            data1 = dev.read(ep_in.bEndpointAddress, 5, timeout=2000)
            print(f"[+] Получен ответ ({len(data1)} bytes): {bytes(data1).hex()}")
        except usb.core.USBError as e:
            print(f"[!] Ошибка чтения данных: {e}")

    # Читаем CSW (13 байт)
    if ep_in:
        try:
            csw1 = dev.read(ep_in.bEndpointAddress, 13, timeout=2000)
            csw_bytes = bytes(csw1)
            if csw_bytes[:4] == b'USBS':
                csw_status = csw_bytes[12]
                print(f"[+] CSW1: status={csw_status} ({'GOOD' if csw_status == 0 else 'FAILED'})")
            else:
                print(f"[+] CSW1 raw: {csw_bytes.hex()}")
        except usb.core.USBError as e:
            print(f"[!] Ошибка чтения CSW1: {e}")

    time.sleep(0.1)

    # =====================================================================
    # MAGIC PACKET 2: VENDOR SCSI 0xFD с CDB[15]=0xF2 (OUT, 0 bytes) — SWITCH!
    # =====================================================================
    cdb2 = bytes([0xFD, 0x00, 0x00, 0x00, 0x00, 0x00,
                  0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
                  0x00, 0x00, 0x00, 0xF2])
    tag2 = next_tag()
    cbw2 = make_cbw(tag2, 0, 0x00, 0, cdb2)  # OUT, 0 bytes

    print()
    print(f"[*] Magic Packet 2 (VENDOR 0xFD, CDB[15]=0xF2, OUT, 0 bytes) — SWITCH COMMAND:")
    print(f"    CBW: {cbw2.hex()}")
    print(f"    CDB: {cdb2.hex()}")

    try:
        written = dev.write(ep_out.bEndpointAddress, cbw2, timeout=5000)
        print(f"[+] CBW2 отправлен ({written} bytes)")
    except usb.core.USBError as e:
        print(f"[!] Ошибка отправки CBW2: {e} (это может быть нормально — устройство переключается)")

    # После CBW2 устройство может сразу отключиться (USB disconnect)
    # и переподключиться с новым VID:PID
    if ep_in:
        try:
            csw2 = dev.read(ep_in.bEndpointAddress, 13, timeout=1000)
            print(f"[+] CSW2 raw: {bytes(csw2).hex()}")
        except usb.core.USBError as e:
            print(f"[!] Нет CSW2 (нормально — устройство переключается): {e}")

    print()
    print("[*] Ждём переключения устройства...")
    
    # Освобождаем ресурсы
    try:
        usb.util.release_interface(dev, intf.bInterfaceNumber)
    except Exception:
        pass
    try:
        usb.util.dispose_resources(dev)
    except Exception:
        pass

    # Ждём появления WiFi устройства
    for i in range(15):
        time.sleep(1)
        wifi_dev = usb.core.find(idVendor=WIFI_VID, idProduct=WIFI_PID)
        if wifi_dev is not None:
            print(f"[+] WiFi устройство появилось (VID={WIFI_VID:04X} PID={WIFI_PID:04X}) через {i+1} сек!")
            print(f"[+] УСПЕХ! Адаптер переключён в WiFi режим.")
            return True
        
        # Проверим не исчезло ли storage устройство
        still_storage = usb.core.find(idVendor=STORAGE_VID, idProduct=STORAGE_PID)
        if still_storage is None and wifi_dev is None:
            print(f"[*] Storage устройство отключилось, ждём WiFi... ({i+1}/15)")
        
        print(f"[*] Ожидание... ({i+1}/15)")

    print(f"[!] Устройство не появилось в WiFi режиме за 15 секунд")
    print(f"[!] Проверьте: lsusb | grep -E '(1111:1111|0e8d:7961)'")
    return False


def check_status():
    """Проверяем текущий статус устройства"""
    storage = usb.core.find(idVendor=STORAGE_VID, idProduct=STORAGE_PID)
    wifi = usb.core.find(idVendor=WIFI_VID, idProduct=WIFI_PID)
    
    print("=== Статус устройства ===")
    if storage:
        print(f"[STORAGE] VID={STORAGE_VID:04X} PID={STORAGE_PID:04X} — устройство в storage режиме, нужен modeswitch")
    if wifi:
        print(f"[WIFI]    VID={WIFI_VID:04X} PID={WIFI_PID:04X} — устройство уже в WiFi режиме!")
    if not storage and not wifi:
        print("[NONE] Ни одного из нужных устройств не найдено. Подключите адаптер.")
    return storage, wifi


if __name__ == '__main__':
    parser = argparse.ArgumentParser(
        description='Modeswitch для MediaTek MT7921U (LGX WIFI6 / AIC M7921)\n'
                    'Переключает из USB Storage (1111:1111) в WiFi режим (0E8D:7961)',
        formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument('--check', action='store_true', help='Только проверить статус')
    parser.add_argument('--verbose', '-v', action='store_true', help='Подробный вывод')
    args = parser.parse_args()

    if args.check:
        check_status()
        sys.exit(0)

    print("=" * 60)
    print("MediaTek MT7921U USB Modeswitch")
    print("Storage (1111:1111) → WiFi (0E8D:7961)")
    print("=" * 60)
    print()

    storage, wifi = check_status()
    print()

    if wifi and not storage:
        print("[+] Устройство уже в WiFi режиме!")
        sys.exit(0)

    if not storage:
        print("[!] Устройство в Storage режиме не найдено.")
        sys.exit(1)

    success = modeswitch()
    sys.exit(0 if success else 1)
