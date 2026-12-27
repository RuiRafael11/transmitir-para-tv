<p align="center"><img src="assets/logo.png" width="128" alt="Mascote: uma TV sorridente com antenas"></p>

# Transmitir para a TV

Mostra o ecrã e o som do PC numa TV LG pela rede de casa, com um botão para começar e outro para parar. Gratuito, sem contas e sem instalar nada na TV.

## O que precisa hoje

- Windows 10 ou 11 e [Python 3.9+](https://www.python.org/downloads/) (com a opção «Add to PATH»).
- Placa gráfica NVIDIA com NVENC.
- TV LG com webOS, na mesma rede do PC.

Foi testado num único PC (Windows 11, NVIDIA RTX, ligado por cabo) com uma única TV LG por Wi-Fi. Outros PC e TV estão no [roadmap](ROADMAP.md).

## Instalar

Transfira o projeto (**Code → Download ZIP**), extraia-o, abra o PowerShell nessa pasta e corra:

```powershell
powershell -ExecutionPolicy Bypass -File .\instalar.ps1
```

O instalador não pede administrador e não põe nada a arrancar com o Windows. Transfere o ffmpeg (cerca de 200 MB) e cria um atalho no Ambiente de Trabalho.

## Usar

1. Ligue a TV e abra «Transmitir para a TV» no Ambiente de Trabalho.
2. Escolha o modo, o ecrã e se quer enviar o som.
3. Clique em «Começar a transmitir». Na primeira vez, aceite o pedido na TV com o comando.
4. Clique em «Parar» para acabar ou antes de mudar de modo.

Se a Firewall do Windows perguntar, autorize o Python só em redes privadas.

| Modo | Imagem | Para quê |
| --- | --- | --- |
| Estável | 720p, 30 imagens/s | Uso normal e Wi-Fi fraco |
| Mais detalhe | 1080p, 30 imagens/s | Ler texto; tem mais atraso |
| Movimento rápido | 720p, 60 imagens/s | Vídeo com movimento |
| Baixo atraso | 1080p, 60 imagens/s | Menor atraso; exige um monitor de 1920 × 1080 |

No modo «Baixo atraso», o atraso mediano **estimado** foi de cerca de 195 ms na TV de teste, depois de estabilizar (pode demorar cerca de 20 a 40 segundos). Para medir o atraso real, abra «Relógio de teste» e fotografe o PC e a TV juntos.

## Privacidade e segurança

- Tudo circula dentro da sua rede. Nada é enviado para a Internet.
- A imagem e o som **não são encriptados** na rede local. Use só em redes de confiança.
- Só o endereço da TV escolhida pode ver a transmissão.
- A autorização da TV fica guardada em `%LOCALAPPDATA%\TransmitirTV\config.json`. Não partilhe esse ficheiro nem os registos `.log`.

## Desinstalar

Feche a ferramenta e apague o atalho e a pasta `%LOCALAPPDATA%\TransmitirTV`. Pode também remover a autorização nas definições da TV.

## Como funciona

`gui.pyw` encontra a TV (SSDP) e abre a página da transmissão no browser dela (API do webOS). `server.py` captura o ecrã com o ffmpeg (Desktop Duplication + NVENC H.264) e envia-o por WebSocket. `player.html` reproduz o vídeo (MSE) e o som (Web Audio), e controla o atraso. `audiocap.cs` captura o som do Windows (WASAPI).

Testes, sem precisar de TV:

```powershell
python tests/test_access.py
node tests/test_drain.cjs
```

## Licença

[MIT](LICENSE). O ffmpeg é transferido à parte e tem a sua própria licença (GPL). Projeto independente, sem ligação à LG.
