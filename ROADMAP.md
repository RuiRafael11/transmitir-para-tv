# Roadmap

Objetivo: funcionar bem em **qualquer portátil ou desktop** e com **qualquer TV**. Nada nesta lista está feito; a ordem é a prioridade prevista.

## 1. Qualquer PC

- [ ] Detetar e testar no arranque o melhor codificador disponível: NVIDIA (NVENC), Intel (Quick Sync), AMD (AMF) e, sem nenhum destes, o processador (x264).
- [ ] Portáteis com duas placas gráficas: capturar pela placa que controla o ecrã.
- [ ] Qualquer resolução e formato de ecrã (1440p, 4K, ultrawide, 16:10), escala do Windows e HDR.
- [ ] «Baixo atraso» em monitores que não sejam 1920 × 1080.
- [ ] Portáteis a bateria: modo económico, com menos consumo e calor.
- [ ] PC ligado por Wi-Fi: ajustar a qualidade à rede em tempo real.
- [ ] macOS e Linux.

## 2. Qualquer TV

- [ ] Modo universal: abrir a transmissão no browser de qualquer TV com um endereço curto ou código QR, protegido por um PIN.
- [ ] LG: testar mais modelos e versões do webOS.
- [ ] Samsung (Tizen).
- [ ] Android TV, Google TV e Chromecast.
- [ ] Fire TV e Roku.
- [ ] TV antigas sem browser: alternativa por DLNA, com mais atraso.
- [ ] Escolher a TV quando há mais do que uma na rede.

## 3. Otimização automática

- [ ] Teste rápido na primeira ligação, para escolher resolução, imagens/s, débito e margem de vídeo certos para cada par PC + TV.
- [ ] Guardar um perfil por TV, em vez dos valores atuais afinados numa única LG.
- [ ] Baixar o atraso para menos de 150 ms onde a TV o permita (WebRTC incluído).
- [ ] Medir o atraso real, e não só estimá-lo.

## 4. Mais simples de instalar

- [ ] Um único instalador, sem precisar de Python.
- [ ] Interface em inglês.
- [ ] Lista pública de PC e TV testados.
