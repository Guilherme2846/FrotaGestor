# Histórico de atualizações do Nodek Fleet

As versões aparecem da mais recente para a mais antiga. A data indica quando cada versão foi publicada.

## 1.2.3 — 07/12/2026

- Nodek Fleet passa a identificar o sistema, os relatórios e o instalador do Windows.
- Para abrir, use Abrir_Nodek_Fleet.cmd. As contas e os backups existentes continuam compatíveis.

## 1.2.2 — 07/12/2026

- Nome provisório Gsys no login, menus, relatórios, instalador e atalhos do Windows.
- Abra o sistema pelo arquivo Abrir_Gsys.cmd. As contas e o endereço dos backups anteriores são preservados.

## 1.2.1 — 07/12/2026

- Histórico, filtros, relatórios e CSV usam o modelo atual do cadastro da placa. Se estiver vazio ou faltar cadastro, vale o modelo da nota.
- A média geral em km/L ganha destaque no topo dos dois relatórios A4.
- A coluna de médias por veículo fica destacada em Abastecimentos. A Conferência mostra a média ao lado da placa e realça a média de cada trecho.
- Os rótulos diferenciam consumo de diesel (km/L), preço do diesel (R$/L) e custo de diesel e ARLA por quilômetro (R$/km).

## 1.2.0 — 05/12/2026

### Abastecimentos e relatórios

- Quando duas notas têm o mesmo hodômetro, o sistema soma os litros complementares ao próximo trecho com avanço de quilometragem.
- A conferência mostra se um abastecimento parcial ainda aguarda o próximo tanque cheio ou em qual data entrou no cálculo.
- Os relatórios sinalizam trechos com mais de um motorista. A média do trecho corresponde ao veículo.
- Nos dias com troca de hodômetro, o relatório A4 segue a mesma ordem de lançamento usada no cálculo.
- O histórico exibe 50 notas por página. Os totais e as exportações consideram todo o período filtrado.

### Cadastros e conferência

- Edições e exclusões pedem um motivo. O sistema registra o conteúdo anterior, a conta e o horário da alteração.
- A tela Diagnóstico mostra as últimas 100 alterações da conta, a versão instalada e a última sincronização confirmada.
- Se outra aba alterar um cadastro durante a edição, o sistema pede que você reabra o registro antes de salvar.

### Backup e instalação

- Cada conta tem sua própria configuração de backup. O Windows protege a chave e o token no perfil do usuário.
- O envio exige um repositório privado. Alterar a chave ou o destino exige confirmação.
- A restauração verifica a estrutura e os dados do backup antes da troca. Se alguém alterar a base local durante o download, a operação é interrompida.
- O instalador passou a verificar a versão exata da biblioteca de criptografia.

**Ao atualizar**, feche o programa, copie a pasta da instalação e extraia o ZIP na pasta que contém o arquivo app.py. Abra 00_INSTALAR_E_ABRIR.cmd com internet e confira os totais antes do próximo envio. Guarde a chave original para recuperar os backups em outro computador.
