// Relay control pins
const int relayPins[] = {2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20};
const int numRelays = 19;

#define SENSOR_SERIAL Serial1
#define PC_SERIAL Serial

float lastTemperature = -273.15;
float lastHumidity = -1.0;
unsigned long lastSensorRead = 0;

void setup() {
  for (int i = 0; i < numRelays; i++) {
    pinMode(relayPins[i], OUTPUT);
    digitalWrite(relayPins[i], LOW);
  }

  PC_SERIAL.begin(115200);
  SENSOR_SERIAL.begin(9600);
}

void loop() {
  // 读取传感器
  while (SENSOR_SERIAL.available()) {
    String line = SENSOR_SERIAL.readStringUntil('\n');
    line.trim();
    if (line.length() > 0) {
      float t = parseTemperature(line);
      float h = parseHumidity(line);
      if (!isnan(t)) {
        lastTemperature = t;
        lastSensorRead = millis();
      }
      if (!isnan(h)) {
        lastHumidity = h;
      }
    }
  }

  // 处理 PC 命令
  if (PC_SERIAL.available()) {
    String cmd = PC_SERIAL.readStringUntil('\n');
    cmd.trim();
    processCommand(cmd);
  }
}

// 解析 "R:023.4RH 041.6C" 里的温度
float parseTemperature(String str) {
  int cIdx = str.indexOf('C');
  if (cIdx == -1) return NAN;
  int spaceIdx = str.lastIndexOf(' ', cIdx);
  if (spaceIdx == -1) return NAN;
  String tempStr = str.substring(spaceIdx + 1, cIdx);
  tempStr.trim();
  return tempStr.toFloat();
}

// 解析 "R:023.4RH 041.6C" 里的湿度
float parseHumidity(String str) {
  int rIdx = str.indexOf("R:");
  if (rIdx == -1) return NAN;
  int rhIdx = str.indexOf("RH", rIdx);
  if (rhIdx == -1) return NAN;
  String humStr = str.substring(rIdx + 2, rhIdx);
  humStr.trim();
  return humStr.toFloat();
}

void processCommand(String cmd) {
  if (cmd.equals("ON_ALL")) {
    for (int i = 0; i < numRelays; i++) digitalWrite(relayPins[i], HIGH);
  }
  else if (cmd.equals("OFF_ALL")) {
    for (int i = 0; i < numRelays; i++) digitalWrite(relayPins[i], LOW);
  }
  else if (cmd.startsWith("ON")) {
    int ch = cmd.substring(2).toInt();
    if (ch >= 2 && ch <= 20) digitalWrite(relayPins[ch - 2], HIGH);
  }
  else if (cmd.startsWith("OFF")) {
    int ch = cmd.substring(3).toInt();
    if (ch >= 2 && ch <= 20) digitalWrite(relayPins[ch - 2], LOW);
  }
  else if (cmd.equals("TEMP")) {
    if (lastTemperature > -100) PC_SERIAL.println(String(lastTemperature, 1));
    else PC_SERIAL.println("ERROR no temperature data");
  }
  else if (cmd.equals("HUM")) {
    if (lastHumidity >= 0) PC_SERIAL.println(String(lastHumidity, 1));
    else PC_SERIAL.println("ERROR no humidity data");
  }
  else if (cmd.equals("RAW_TEMP")) {
    if (lastTemperature > -100) PC_SERIAL.println(String(lastTemperature, 1));
    else PC_SERIAL.println("ERROR no temperature data");
  }
  else if (cmd.equals("STATUS")) {
    String status = "";
    for (int i = 0; i < numRelays; i++) {
      int ch = i + 2;
      status += String(ch) + ":" + (digitalRead(relayPins[i]) ? "ON" : "OFF") + " ";
    }
    PC_SERIAL.println(status);
  }
  else {
    PC_SERIAL.println("ERROR unknown command");
  }
}