from machine import Pin, SPI
import time

CMD_WRITE = 0b00
CMD_INC = 0b01
CMD_DEC = 0b10
CMD_READ = 0b11

ADDR_WIPER0 = 0x00
ADDR_WIPER1 = 0x01
ADDR_TCON = 0x04
ADDR_STATUS = 0x05

RA_PIN = 0x04
RB_PIN = 0x01
R0A_PIN = RA_PIN
R0B_PIN = RB_PIN
R1A_PIN = RA_PIN << 4
R1B_PIN = RB_PIN << 4

class MCP4231:
    def __init__(self, spi, cs_pin):
        self.spi = spi
        self.cs = cs_pin
        self.cs.init(Pin.OUT, value=1)

    def _xfer16(self, b0, b1):
        rx = bytearray(2)
        tx = bytes((b0 & 0xFF, b1 & 0xFF))
        self.cs.value(0)
        try:
            self.spi.write_readinto(tx, rx)
        finally:
            self.cs.value(1)
        return rx

    def _xfer8(self, b0):
        rx = bytearray(1)
        tx = bytes([b0 & 0xFF])
        self.cs.value(0)
        try:
            self.spi.write_readinto(tx, rx)
        finally:
            self.cs.value(1)
        return rx

    def increase(self, addr):
        self._xfer8(((addr & 0x0F) << 4) | ((CMD_INC & 0x03) << 2))

    def decrease(self, addr):
        self._xfer8(((addr & 0x0F) << 4) | ((CMD_DEC & 0x03) << 2))
        
    def write(self, addr, value):
        b0 = ((addr & 0x0F) << 4) | ((CMD_WRITE & 0x03) << 2) | ((value >> 8) & 0x03)
        b1 = value & 0xFF
        self._xfer16(b0, b1)

    def read(self, addr):
        b0 = ((addr & 0x0F) << 4) | ((CMD_READ & 0x03) << 2) | 0x03
        rx = self._xfer16(b0, 0xFF)
        return ((rx[0] & 0x03) << 8) | rx[1]

class DebouncedInput:
    def __init__(self, pin: Pin):
        self.pin: Pin = pin
        self._debounce: int = 0
        self._status: bool = False
        self._triggered: bool = False
        self.callback: callable = lambda: False
    
    def set_callback(self, callback: callable):
        self.callback = callback
    
    def update(self, delta: float):
        if not self.pin.value():
            if self._debounce != 255:
                self._debounce += 1
        else:
            if self._debounce != 0:
                self._debounce -= 1
                
        if 239 < self._debounce:
            self._status = True
        elif self._debounce < 16:
            self._status = False

        if not self._status:
            self._triggered = False
            
        if self._status and not self._triggered:
            self._triggered = True
            self.callback()

class DigitalPot:
    def __init__(self, device: MCP4231, wiper_adress: int):
        self._device = device
        self._wiper_adress = wiper_adress
        self._value: float = 1
        self._velocity: float = 10
        
        # Reset MCP4231
        self._device.write(self._wiper_adress, self.scale_value(self._value))
        self.set_terminals(0xf)
    
    def update(self, delta: float):
        new_value = self._value + (self._velocity * delta)
        self.set_value(new_value)
        
    def scale_value(self, value: float) -> int:
        value = min(1, max(0, value))
        value = value**4
        return int(value * 128.999)
        
    def set_value(self, value: float):
        
        old_int = self.scale_value(self._value)
        new_int = self.scale_value(value)
        
        if value <= 0:
            value = 0
            self.set_terminals(0xf ^ RA_PIN)
        elif 1 <= value:
            value =  1
            self.set_terminals(0xf ^ RB_PIN)
        elif old_int == 0 or old_int == 128:
            self.set_terminals(0xf)        

        self._value = value
        
        if new_int == old_int:
            return
        
        if new_int - old_int == 1:
            print(f"Increasing {self._wiper_adress} {old_int} -> {new_int}")
            self._device.increase(self._wiper_adress)
        elif old_int - new_int == 1:
            print(f"Decreasing {self._wiper_adress} {old_int} -> {new_int}")
            self._device.decrease(self._wiper_adress)
        elif 1 < abs(new_int - old_int):
            print(f"Changing {self._wiper_adress} to {new_int}")
            self._device.write(self._wiper_adress, new_int)

    def turn_off(self):
        self._velocity = abs(self._velocity)

    def turn_on(self):
        self._velocity = -abs(self._velocity)
        
    def change_state(self):
        self._velocity *= -1

    def set_terminals(self, status: int):
        old_value = self._device.read(ADDR_TCON)
        value = old_value
        shift_count = self._wiper_adress * 4
        value &= ~(0x0f << shift_count)
        value |= status << shift_count
        if old_value != value:
            print(f"TCON write, old: 0x{old_value:02X}, new: 0x{value:02X}")
            self._device.write(ADDR_TCON, value)
        
class Mixer:
    def __init__(self, device: MCP4231, sw1: DebouncedInput, sw2: DebouncedInput):
        self.device = device
        self.pot_1 = DigitalPot(device, ADDR_WIPER0)
        self.pot_2 = DigitalPot(device, ADDR_WIPER1)
        self.switch_1 = sw1
        self.switch_1.set_callback(lambda: self.change_state(self.pot_1, self.pot_2))
        self.switch_2 = sw2
        self.switch_2.set_callback(lambda: self.change_state(self.pot_2, self.pot_1))
        
    def update(self, delta: float):
        self.switch_1.update(delta)
        self.switch_2.update(delta)
        self.pot_1.update(delta)
        self.pot_2.update(delta)
        
    def change_state(self, main_pot: DigitalPot, other_pot: DigitalPot):
        main_pot.change_state()
        other_pot.turn_off()
        
        
spi = SPI(
    0,
    baudrate=1_000_000,
    polarity=0,
    phase=0,
    sck=Pin(18),
    mosi=Pin(19),
    miso=Pin(16),
)
cs = Pin(17, Pin.OUT, value=1)

digital_pot = MCP4231(spi, cs)
switch_1 = DebouncedInput(Pin(7, Pin.IN, Pin.PULL_UP))
switch_2 = DebouncedInput(Pin(6, Pin.IN, Pin.PULL_UP))
mix = Mixer(digital_pot, switch_1, switch_2)

timer = time.ticks_ms()
other_timer = time.time()
while True:
    delta_time_ms = time.ticks_ms() - timer
    timer += delta_time_ms
    mix.update(delta_time_ms/1_000)
    
    if time.time() - other_timer > 3 and False:
        other_timer = time.time()
        mix.change_state(mix.pot_1, mix.pot_2)

