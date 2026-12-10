# Publicar base completa 5.1.42

1. Extraia este ZIP no computador.
2. Na raiz do repositório ALMDPSP/preload_app (main), use Add file > Upload files.
3. Envie todos os arquivos extraídos, incluindo release-assets.zip, restore_release_assets.py, release_manifest.json e start.sh. Envie também as pastas static e templates completas.
4. Confirme em Commit changes e aguarde o deploy ficar Live. Mantenha o Start Command como bash start.sh.
5. A inicialização prepara automaticamente os arquivos de static e templates a partir de release-assets.zip e confere a integridade antes de acessar o banco.
6. No log, confira: Interface 5.1.42 conferida e Base completa conferida - versão 5.1.42.
7. Atualize o navegador com Ctrl + Shift + R e baixe novamente o PDF executivo.

IMPORTANTE: release-assets.zip é um arquivo do programa e deve permanecer fechado na raiz do GitHub. O próprio serviço o utiliza para preparar as pastas de interface.

A preparação da interface confere os arquivos. Após isso, a inicialização aplica uma única vez a referência de quantidades da planilha às lojas elegíveis; não modifica cutovers ou checklists. Não apague, restaure ou reimporte os dados do Neon. Os usuários, cutovers, PDVs e históricos já salvos permanecem no banco existente.


Após o deploy, abra Controle de Rollout. Os contatos de GR/GGL aparecerão automaticamente nas lojas com código correspondente à planilha. Use Editar / agendar para completar os dados operacionais. Para importar ondas, baixe o modelo dentro da tela e use Importar ondas / contatos. O envio só é aplicado depois de conferir e confirmar a prévia.

A referência de contatos não substitui cadastros operacionais já salvos. A publicação não modifica os cutovers, os aceites nem a quantidade de PDVs prevista de cada loja.


O Controle de Rollout agora mostra a execução automática por loja, calculada pelos PDVs previstos e pelos aceites salvos. A situação de agendamento da visita é independente. Não é necessário dar baixa manual no controle após concluir os cutovers: confira o progresso na coluna Execução do cutover. A tela consulta as alterações a cada 30 segundos enquanto estiver aberta e visível.
